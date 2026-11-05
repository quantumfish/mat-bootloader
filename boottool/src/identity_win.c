#ifdef _WIN32

#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shlobj.h>
#include <knownfolders.h>
#include <objbase.h>
#include <sddl.h>

#include "mat_boottool.h"
#include "identity_internal.h"

#include <stdio.h>
#include <string.h>
#include <wchar.h>

#define MAT_ID_POLL_MS 100u
#define MAT_ID_MUTEX_NAME L"Global\\MATBootTool.Identity.UTC20.v1"
#define MAT_ID_JOURNAL_NAME L"\\identity-utc20-v1.journal"
#define MAT_FILETIME_UNIX_EPOCH UINT64_C(116444736000000000)

/* New objects are shared by authenticated local users, not by an Everyone ACL.
 * Existing ACLs are never weakened. Failure to access them is a hard failure.
 * The journal is accident/corruption-detecting, not hostile-user tamper-proof. */
static const wchar_t mutex_sddl[] =
    L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x00100001;;;AU)";
static const wchar_t directory_sddl[] =
    L"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x001201bf;;;AU)";

static int win_identity_error(mat_error *error, const char *message)
{
    if (error != NULL) {
        (void)snprintf(error->message, sizeof error->message, "%s", message);
    }
    return -1;
}

static int win_identity_api_error(mat_error *error, const char *operation, DWORD code)
{
    if (error != NULL) {
        (void)snprintf(error->message, sizeof error->message,
                       "%s failed (Windows error %lu). No private identity journal will be used.",
                       operation, (unsigned long)code);
    }
    return -1;
}

static int is_cancelled(mat_cancel_fn cancelled, void *context)
{
    return cancelled != NULL && cancelled(context);
}

static int utc_unix_ms(uint64_t *now, mat_error *error)
{
    FILETIME ft;
    uint64_t ticks;
    GetSystemTimeAsFileTime(&ft);
    ticks = ((uint64_t)ft.dwHighDateTime << 32) | (uint64_t)ft.dwLowDateTime;
    if (ticks < MAT_FILETIME_UNIX_EPOCH) {
        return win_identity_error(error, "Computer UTC precedes the Unix epoch.");
    }
    *now = (ticks - MAT_FILETIME_UNIX_EPOCH) / UINT64_C(10000);
    return 1;
}

static int journal_paths(wchar_t directory[MAX_PATH], wchar_t path[MAX_PATH],
                          mat_error *error)
{
    PWSTR known = NULL;
    HRESULT init, result;
    size_t base_len, dir_len;
    int uninitialize;
    const wchar_t suffix[] = L"\\MATBootTool";

    init = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    uninitialize = SUCCEEDED(init);
    if (FAILED(init) && init != RPC_E_CHANGED_MODE) {
        return win_identity_api_error(error, "Initialize COM for the ProgramData known folder", (DWORD)init);
    }
    result = SHGetKnownFolderPath(&FOLDERID_ProgramData, 0, NULL, &known);
    if (FAILED(result) || known == NULL) {
        if (known != NULL) CoTaskMemFree(known);
        if (uninitialize) CoUninitialize();
        return win_identity_api_error(error, "Resolve machine-wide ProgramData", (DWORD)result);
    }
    base_len = wcslen(known);
    dir_len = base_len + (sizeof suffix / sizeof suffix[0]) - 1u;
    if (dir_len + (sizeof MAT_ID_JOURNAL_NAME / sizeof(wchar_t)) > MAX_PATH) {
        CoTaskMemFree(known);
        if (uninitialize) CoUninitialize();
        return win_identity_error(error, "The machine-wide identity journal path exceeds the supported Windows path length.");
    }
    wmemcpy(directory, known, base_len);
    wmemcpy(directory + base_len, suffix, sizeof suffix / sizeof suffix[0]);
    wmemcpy(path, directory, dir_len);
    wmemcpy(path + dir_len, MAT_ID_JOURNAL_NAME,
             sizeof MAT_ID_JOURNAL_NAME / sizeof(wchar_t));
    CoTaskMemFree(known);
    if (uninitialize) CoUninitialize();
    return 1;
}

static int security_attributes(const wchar_t *sddl, SECURITY_ATTRIBUTES *sa,
                                PSECURITY_DESCRIPTOR *descriptor, mat_error *error)
{
    memset(sa, 0, sizeof *sa);
    *descriptor = NULL;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION_1, descriptor, NULL)) {
        return win_identity_api_error(error, "Create identity journal security descriptor", GetLastError());
    }
    sa->nLength = sizeof *sa;
    sa->lpSecurityDescriptor = *descriptor;
    sa->bInheritHandle = FALSE;
    return 1;
}

static int acquire_identity_mutex(HANDLE mutex, mat_cancel_fn cancelled,
                                   mat_progress_fn progress, void *context,
                                   mat_error *error)
{
    ULONGLONG last_report = 0;
    int reported = 0;
    for (;;) {
        DWORD result;
        ULONGLONG tick;
        if (is_cancelled(cancelled, context)) return 0;
        result = WaitForSingleObject(mutex, MAT_ID_POLL_MS);
        if (result == WAIT_OBJECT_0 || result == WAIT_ABANDONED) {
            /* Always validate the complete journal, including after abandonment. */
            return 1;
        }
        if (result != WAIT_TIMEOUT) {
            return win_identity_api_error(error, "Wait for the machine-wide identity mutex", GetLastError());
        }
        tick = GetTickCount64();
        if (progress != NULL && (!reported || tick - last_report >= 1000u)) {
            progress(context, L"Waiting for another GUI/CLI identity reservation...");
            last_report = tick;
            reported = 1;
        }
    }
}

static int wait_for_utc(uint64_t target, mat_cancel_fn cancelled,
                        mat_progress_fn progress, void *context, mat_error *error)
{
    ULONGLONG last_report = 0;
    int reported = 0;
    for (;;) {
        uint64_t now, remaining;
        ULONGLONG tick;
        DWORD delay;
        if (is_cancelled(cancelled, context)) return 0;
        if (utc_unix_ms(&now, error) != 1) return -1;
        if (now < MAT_EPOCH_UNIX_MS) {
            return win_identity_error(error, "Computer UTC moved before the identity epoch; reservation cancelled.");
        }
        if (now >= target) return 1;
        remaining = target - now;
        tick = GetTickCount64();
        if (progress != NULL && (!reported || tick - last_report >= 1000u)) {
            wchar_t message[192];
            int formatted = swprintf(message, sizeof message / sizeof message[0],
                L"Waiting for a free 20-second UTC identity interval: %llu ms remaining. Check UTC if this is unexpected.",
                (unsigned long long)remaining);
            if (formatted < 0 || (size_t)formatted >= sizeof message / sizeof message[0]) {
                progress(context, L"Waiting for a free 20-second UTC identity interval. Check computer UTC if this wait is unexpected.");
            } else {
                progress(context, message);
            }
            last_report = tick;
            reported = 1;
        }
        delay = remaining < MAT_ID_POLL_MS ? (DWORD)remaining : MAT_ID_POLL_MS;
        Sleep(delay);
    }
}

static int read_exact(HANDLE file, uint8_t *bytes, DWORD length, mat_error *error)
{
    DWORD offset = 0;
    while (offset < length) {
        DWORD read_count = 0;
        if (!ReadFile(file, bytes + offset, length - offset, &read_count, NULL)) {
            return win_identity_api_error(error, "Read the machine-wide identity journal", GetLastError());
        }
        if (read_count == 0) {
            return win_identity_error(error, "Identity journal ended unexpectedly; refusing automatic repair.");
        }
        offset += read_count;
    }
    return 1;
}

static int validate_journal(HANDLE file, mat_id_journal_state *state,
                             mat_cancel_fn cancelled, void *context, mat_error *error)
{
    uint8_t header[MAT_ID_JOURNAL_HEADER_BYTES];
    uint8_t records[MAT_ID_JOURNAL_RECORD_BYTES * 128u];
    LARGE_INTEGER size, start;
    uint64_t remaining;
    BY_HANDLE_FILE_INFORMATION information;
    if (GetFileType(file) != FILE_TYPE_DISK) {
        return win_identity_error(error, "The identity journal is not a disk file.");
    }
    if (!GetFileInformationByHandle(file, &information)) {
        return win_identity_api_error(error, "Inspect the identity journal file", GetLastError());
    }
    if ((information.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) != 0 ||
        information.nNumberOfLinks != 1) {
        return win_identity_error(error, "Identity journal links, reparse points, and directories are not accepted.");
    }
    if (!GetFileSizeEx(file, &size)) {
        return win_identity_api_error(error, "Read the identity journal length", GetLastError());
    }
    if (size.QuadPart < MAT_ID_JOURNAL_HEADER_BYTES ||
        ((uint64_t)size.QuadPart - MAT_ID_JOURNAL_HEADER_BYTES) % MAT_ID_JOURNAL_RECORD_BYTES != 0) {
        return win_identity_error(error, "Identity journal is truncated or has trailing data; no automatic repair is allowed.");
    }
    start.QuadPart = 0;
    if (!SetFilePointerEx(file, start, NULL, FILE_BEGIN)) {
        return win_identity_api_error(error, "Seek the identity journal", GetLastError());
    }
    if (read_exact(file, header, sizeof header, error) != 1 ||
        mat_id_journal_begin(header, sizeof header, state, error) != 1) return -1;
    remaining = (uint64_t)size.QuadPart - sizeof header;
    while (remaining != 0) {
        DWORD amount = remaining < sizeof records ? (DWORD)remaining : (DWORD)sizeof records;
        DWORD offset;
        if (is_cancelled(cancelled, context)) return 0;
        if (read_exact(file, records, amount, error) != 1) return -1;
        for (offset = 0; offset < amount; offset += MAT_ID_JOURNAL_RECORD_BYTES) {
            if (mat_id_journal_read(records + offset, MAT_ID_JOURNAL_RECORD_BYTES,
                                    state, error) != 1) return -1;
        }
        remaining -= amount;
    }
    return 1;
}

static int open_journal(const wchar_t *directory, const wchar_t *path,
                         HANDLE *directory_handle, HANDLE *file,
                         mat_error *error)
{
    SECURITY_ATTRIBUTES sa;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    BY_HANDLE_FILE_INFORMATION information;
    int created;
    DWORD code;
    uint8_t header[MAT_ID_JOURNAL_HEADER_BYTES];
    DWORD written = 0;
    BOOL write_ok;

    *directory_handle = INVALID_HANDLE_VALUE;
    *file = INVALID_HANDLE_VALUE;
    if (security_attributes(directory_sddl, &sa, &descriptor, error) != 1) return -1;
    created = CreateDirectoryW(directory, &sa) != FALSE;
    code = created ? ERROR_SUCCESS : GetLastError();
    LocalFree(descriptor);
    if (!created && code != ERROR_ALREADY_EXISTS) {
        return win_identity_api_error(error, "Create ProgramData\\MATBootTool", code);
    }
    *directory_handle = CreateFileW(directory, FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (*directory_handle == INVALID_HANDLE_VALUE) {
        return win_identity_api_error(error, "Open the machine-wide journal directory", GetLastError());
    }
    if (!GetFileInformationByHandle(*directory_handle, &information)) {
        return win_identity_api_error(error, "Inspect the machine-wide journal directory", GetLastError());
    }
    if ((information.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == 0 ||
        (information.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0) {
        return win_identity_error(error, "ProgramData\\MATBootTool must be a real directory, not a reparse point.");
    }

    *file = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, NULL,
                       created ? CREATE_NEW : OPEN_EXISTING,
                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH | FILE_FLAG_OPEN_REPARSE_POINT,
                       NULL);
    if (*file == INVALID_HANDLE_VALUE) {
        code = GetLastError();
        if (!created && code == ERROR_FILE_NOT_FOUND) {
            return win_identity_error(error,
                "The existing ProgramData\\MATBootTool directory has no identity journal. Refusing to reset lost history; restore the journal or investigate the first-run failure.");
        }
        return win_identity_api_error(error, "Open the machine-wide identity journal", code);
    }
    if (!created) return 1;

    mat_id_journal_header(header);
    write_ok = WriteFile(*file, header, sizeof header, &written, NULL);
    if (!write_ok || written != sizeof header) {
        code = write_ok ? ERROR_WRITE_FAULT : GetLastError();
        (void)FlushFileBuffers(*file);
        return win_identity_api_error(error, "Initialize the identity journal (history was not reset)", code);
    }
    if (!FlushFileBuffers(*file)) {
        return win_identity_api_error(error, "Flush the new identity journal", GetLastError());
    }
    return 1;
}

int mat_win_reserve_identity(mat_identity *identity, mat_cancel_fn cancelled,
                            mat_progress_fn progress, void *context, mat_error *error)
{
    wchar_t directory[MAX_PATH], path[MAX_PATH];
    SECURITY_ATTRIBUTES sa;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    HANDLE mutex = NULL, directory_handle = INVALID_HANDLE_VALUE, file = INVALID_HANDLE_VALUE;
    int owns_mutex = 0, result = -1;
    mat_identity candidate;

    if (error != NULL) error->message[0] = '\0';
    if (identity == NULL) return win_identity_error(error, "Missing identity output.");
    memset(identity, 0, sizeof *identity);
    if (is_cancelled(cancelled, context)) return 0;
    if (journal_paths(directory, path, error) != 1) return -1;
    if (security_attributes(mutex_sddl, &sa, &descriptor, error) != 1) return -1;
    mutex = CreateMutexExW(&sa, MAT_ID_MUTEX_NAME, 0, SYNCHRONIZE | MUTEX_MODIFY_STATE);
    {
        DWORD code = mutex != NULL ? ERROR_SUCCESS : GetLastError();
        LocalFree(descriptor);
        if (mutex == NULL) return win_identity_api_error(error, "Open the machine-wide identity mutex", code);
    }

    for (;;) {
        mat_id_journal_state journal;
        uint64_t now;
        int next;
        uint8_t record[MAT_ID_JOURNAL_RECORD_BYTES];
        DWORD written = 0;
        BOOL write_ok;

        result = acquire_identity_mutex(mutex, cancelled, progress, context, error);
        if (result != 1) goto done;
        owns_mutex = 1;
        if (is_cancelled(cancelled, context)) { result = 0; goto done; }
        if (open_journal(directory, path, &directory_handle, &file, error) != 1) {
            result = -1;
            goto done;
        }
        result = validate_journal(file, &journal, cancelled, context, error);
        if (result != 1) goto done;
        if (utc_unix_ms(&now, error) != 1) { result = -1; goto done; }
        next = mat_identity_next(now, journal.record_count != 0, journal.last_slot,
                                 &candidate, error);
        if (next < 0) { result = -1; goto done; }
        if (next == 1) {
            if (is_cancelled(cancelled, context)) { result = 0; goto done; }
            if (mat_id_journal_encode(&journal, &candidate, now, record, error) != 1) {
                result = -1;
                goto done;
            }
            /* validate_journal left the exclusive file handle at EOF. A partial
             * append stays in place and causes fail-closed validation next time. */
            write_ok = WriteFile(file, record, sizeof record, &written, NULL);
            if (!write_ok || written != sizeof record) {
                DWORD code = write_ok ? ERROR_WRITE_FAULT : GetLastError();
                (void)FlushFileBuffers(file);
                result = win_identity_api_error(error, "Append the identity reservation", code);
                goto done;
            }
            if (!FlushFileBuffers(file)) {
                result = win_identity_api_error(error, "Durably flush the identity reservation", GetLastError());
                goto done;
            }
            /* Cancellation after persistence still consumes the full slot. */
            result = is_cancelled(cancelled, context) ? 0 : 1;
            goto done;
        }

        /* A waiting process must not monopolize the mutex or file. */
        if (!CloseHandle(file)) {
            file = INVALID_HANDLE_VALUE;
            result = win_identity_api_error(error, "Close the identity journal before waiting", GetLastError());
            goto done;
        }
        file = INVALID_HANDLE_VALUE;
        if (!CloseHandle(directory_handle)) {
            directory_handle = INVALID_HANDLE_VALUE;
            result = win_identity_api_error(error, "Close the journal directory before waiting", GetLastError());
            goto done;
        }
        directory_handle = INVALID_HANDLE_VALUE;
        if (!ReleaseMutex(mutex)) {
            result = win_identity_api_error(error, "Release the identity mutex before waiting", GetLastError());
            goto done;
        }
        owns_mutex = 0;
        result = wait_for_utc(candidate.wait_until_unix_ms, cancelled, progress, context, error);
        if (result != 1) goto done;
        /* Never issue the predicted next ID: reread the shared journal and UTC. */
    }

done:
    if (file != INVALID_HANDLE_VALUE && !CloseHandle(file) && result != -1) {
        result = win_identity_api_error(error, "Close the identity journal", GetLastError());
    }
    if (directory_handle != INVALID_HANDLE_VALUE && !CloseHandle(directory_handle) && result != -1) {
        result = win_identity_api_error(error, "Close the journal directory", GetLastError());
    }
    if (owns_mutex && !ReleaseMutex(mutex) && result != -1) {
        result = win_identity_api_error(error, "Release the identity mutex", GetLastError());
    }
    if (mutex != NULL && !CloseHandle(mutex) && result != -1) {
        result = win_identity_api_error(error, "Close the identity mutex", GetLastError());
    }
    if (result == 1) {
        *identity = candidate;
        if (progress != NULL) progress(context, L"Identity reserved durably; a failed provisioning attempt will consume this interval.");
    }
    return result;
}

#else
typedef int mat_identity_win_requires_windows;
#endif
