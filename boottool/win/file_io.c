#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include <objbase.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

/* Reject device namespaces and DOS devices BEFORE opening a handle. Otherwise
 * an allegedly offline --config \\.\COM1 can open a real serial adapter. */
static int safe_local_path(const wchar_t *path, mat_error *error)
{
    wchar_t full[MAT_PATH_CAP];
    const wchar_t *part, *end;
    DWORD length;
    size_t i;
    if (!path || !*path || path[0] == L'\\' || path[0] == L'/') goto reject;
    length = GetFullPathNameW(path, MAT_PATH_CAP, full, NULL);
    if (!length || length >= MAT_PATH_CAP || !iswalpha(full[0]) || full[1] != L':') goto reject;
    for (i = 2; full[i]; ++i) if (full[i] == L':' || full[i] < 32) goto reject;
    for (part = full + 3; *part; part = *end ? end + 1 : end) {
        wchar_t base[16];
        size_t n = 0;
        end = part;
        while (*end && *end != L'\\' && *end != L'/') ++end;
        for (i = 0; part + i < end && part[i] != L'.' && part[i] != L' '; ++i) {
            if (n + 1u < sizeof(base) / sizeof(base[0])) base[n++] = towupper(part[i]);
        }
        base[n] = 0;
        if (!wcscmp(base, L"CON") || !wcscmp(base, L"PRN") || !wcscmp(base, L"AUX") ||
            !wcscmp(base, L"NUL") || !wcscmp(base, L"CLOCK$") ||
            !wcscmp(base, L"CONIN$") || !wcscmp(base, L"CONOUT$") ||
            (n == 4u && (!wcsncmp(base, L"COM", 3) || !wcsncmp(base, L"LPT", 3)) &&
             ((base[3] >= L'0' && base[3] <= L'9') || base[3] == 0xb9 || base[3] == 0xb2 || base[3] == 0xb3))) goto reject;
    }
    return 1;
reject:
    if (error) strcpy(error->message, "Only ordinary local filesystem paths are accepted; device/UNC namespaces, alternate streams and DOS devices are forbidden");
    return 0;
}

static int file_error(mat_error *error, const char *operation)
{
    if (error) snprintf(error->message, sizeof(error->message), "%s (Windows error %lu)",
                        operation, (unsigned long)GetLastError());
    return 0;
}

int mat_win_utf8_to_wide(const char *text, wchar_t *output, size_t capacity)
{
    if (!text || !output || capacity > INT_MAX || !capacity) return 0;
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1,
                               output, (int)capacity) != 0;
}

int mat_win_wide_to_utf8(const wchar_t *text, char *output, size_t capacity)
{
    if (!text || !output || capacity > INT_MAX || !capacity) return 0;
    return WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, -1,
                               output, (int)capacity, NULL, NULL) != 0;
}

static int read_regular(const wchar_t *path, void *buffer, DWORD capacity,
                        DWORD *length, mat_error *error)
{
    HANDLE file;
    FILE_ATTRIBUTE_TAG_INFO attributes;
    LARGE_INTEGER size;
    DWORD count;
    int ok = 0;
    if (!safe_local_path(path, error)) return 0;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                       FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE) return file_error(error, "Cannot open configuration");
    if (!GetFileInformationByHandleEx(file, FileAttributeTagInfo, &attributes, sizeof(attributes)) ||
        (attributes.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) ||
        GetFileType(file) != FILE_TYPE_DISK || !GetFileSizeEx(file, &size) ||
        size.QuadPart < 0 || (ULONGLONG)size.QuadPart > capacity) {
        if (error) snprintf(error->message, sizeof(error->message),
                             "Configuration must be a regular, bounded file (not a reparse point)");
    } else if (!ReadFile(file, buffer, (DWORD)size.QuadPart, &count, NULL) ||
               count != (DWORD)size.QuadPart) {
        file_error(error, "Cannot read complete configuration");
    } else {
        *length = count;
        ok = 1;
    }
    CloseHandle(file);
    return ok;
}

int mat_win_read_config(const wchar_t *path, mat_config *config, mat_error *error)
{
    char *json = (char *)malloc(MAT_MAX_JSON_BYTES + 1u);
    DWORD length = 0;
    int ok;
    if (!json) {
        if (error) strcpy(error->message, "Out of memory");
        return 0;
    }
    ok = read_regular(path, json, MAT_MAX_JSON_BYTES, &length, error);
    if (ok) {
        json[length] = 0;
        ok = mat_config_parse(json, length, config, error);
    }
    free(json);
    return ok;
}

int mat_win_write_new(const wchar_t *path, const void *bytes, size_t length,
                      mat_error *error)
{
    HANDLE file;
    DWORD written;
    int ok;
    if (length > MAXDWORD) {
        if (error) strcpy(error->message, "Output is too large");
        return 0;
    }
    if (!safe_local_path(path, error)) return 0;
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH, NULL);
    if (file == INVALID_HANDLE_VALUE) return file_error(error, "Cannot create new output file");
    ok = WriteFile(file, bytes, (DWORD)length, &written, NULL) &&
         written == (DWORD)length && FlushFileBuffers(file);
    if (!ok) file_error(error, "Output write/flush failed; partial file retained");
    CloseHandle(file);
    return ok;
}

int mat_win_save_config(const wchar_t *path, const mat_config *config,
                        int replace_existing, mat_error *error)
{
    char *json;
    wchar_t *temporary;
    GUID guid;
    wchar_t suffix[80];
    DWORD attributes;
    int ok = 0;
    if (!safe_local_path(path, error)) return 0;
    if (!mat_validate_config(config, 0, error)) return 0;
    json = (char *)malloc(MAT_MAX_JSON_BYTES + 1u);
    temporary = (wchar_t *)malloc(MAT_PATH_CAP * sizeof(wchar_t));
    if (!json || !temporary) {
        if (error) strcpy(error->message, "Out of memory");
        goto done;
    }
    if (!mat_config_format(config, json, MAT_MAX_JSON_BYTES + 1u, error)) goto done;
    if (!replace_existing) { ok = mat_win_write_new(path, json, strlen(json), error); goto done; }
    attributes = GetFileAttributesW(path);
    if (attributes == INVALID_FILE_ATTRIBUTES ||
        (attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
        if (error) strcpy(error->message, "Replace requires an existing regular configuration file");
        goto done;
    }
    if (FAILED(CoCreateGuid(&guid)) || !StringFromGUID2(&guid, suffix, 80) ||
        wcslen(path) + wcslen(suffix) + 5u >= MAT_PATH_CAP) {
        if (error) strcpy(error->message, "Cannot allocate safe replacement filename");
        goto done;
    }
    swprintf(temporary, MAT_PATH_CAP, L"%ls.%ls.tmp", path, suffix);
    if (!mat_win_write_new(temporary, json, strlen(json), error)) goto done;
    /* Preserve the old file if replacement fails. Never fall back to truncation. */
    if (!ReplaceFileW(path, temporary, NULL, 0, NULL, NULL)) {
        file_error(error, "Atomic configuration replacement failed; temporary file retained");
        goto done;
    }
    ok = 1;
done:
    free(temporary);
    free(json);
    return ok;
}

void mat_win_console_write(HANDLE stream, const wchar_t *message)
{
    DWORD mode, written;
    size_t length;
    int required;
    char *utf8;
    if (!stream || stream == INVALID_HANDLE_VALUE || !message) return;
    length = wcslen(message);
    if (length > MAXDWORD) return;
    if (GetConsoleMode(stream, &mode)) {
        WriteConsoleW(stream, message, (DWORD)length, &written, NULL);
        return;
    }
    required = WideCharToMultiByte(CP_UTF8, 0, message, -1, NULL, 0, NULL, NULL);
    if (required <= 0) return;
    utf8 = (char *)malloc((size_t)required);
    if (!utf8) return;
    if (WideCharToMultiByte(CP_UTF8, 0, message, -1, utf8, required, NULL, NULL))
        WriteFile(stream, utf8, (DWORD)(required - 1), &written, NULL);
    free(utf8);
}
