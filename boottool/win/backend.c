/* The only hardware-writing implementation. All frontend paths use this engine.
 * No shell, user-supplied backend switches, signature override, or verify bypass.
 * Cancellation is a request to stop AFTER the current AVRDUDE command completes.
 * Timeouts forcibly terminate the backend and leave target state uncertain.
 */
#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include "backend_manifest.h" /* generated only after pinned payload verification */
#include "quote.h"
#include <setupapi.h>
#include <shlobj.h>
#include <knownfolders.h>
#include <sddl.h>
#include <objbase.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

#define BACKEND_LOG_LIMIT (1024u * 1024u)
#define BACKEND_TIMEOUT_MS 180000u
#define COMMAND_CAP 32767u

typedef struct {
    const mat_win_request *request;
    mat_win_result *result;
    HANDLE log;
    HANDLE hardware_mutex, exe_guard, conf_guard, directory_guard;
    int owns_hardware_mutex;
    int job_ready;
    wchar_t exe[MAT_PATH_CAP];
    mat_error error;
    unsigned command_number;
    char usbasp_sck_mode[16];
    int usbasp_old_vid, usbasp_selected;
    mat_programmer_device selected_usbasp;
} engine;

typedef struct {
    uint8_t flash[MAT_MAX_FLASH_BYTES];
    uint8_t eeprom[MAT_EEPROM_BYTES];
    uint8_t signature[3];
    uint8_t lfuse, hfuse, lock;
} target_snapshot;

static int acquire_hardware_mutex(engine *e)
{
    PSECURITY_DESCRIPTOR descriptor = NULL;
    SECURITY_ATTRIBUTES sa;
    DWORD wait_result;
    /* All supported programmers share one lease for the entire transaction,
     * not merely a subprocess. This prevents two GUI/CLI processes interleaving
     * erase/write/verify/lock after AVRDUDE releases the USB/COM device. */
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x00100001;;;AU)", SDDL_REVISION_1,
            &descriptor, NULL)) return 0;
    sa.nLength = sizeof(sa); sa.lpSecurityDescriptor = descriptor; sa.bInheritHandle = FALSE;
    e->hardware_mutex = CreateMutexExW(&sa, L"Global\\MATBootTool.Provisioning.v1", 0,
                                      SYNCHRONIZE | MUTEX_MODIFY_STATE);
    LocalFree(descriptor);
    if (!e->hardware_mutex) return 0;
    wait_result = WaitForSingleObject(e->hardware_mutex, 0);
    if (wait_result == WAIT_OBJECT_0 || wait_result == WAIT_ABANDONED) e->owns_hardware_mutex = 1;
    if (wait_result != WAIT_OBJECT_0) {
        SetLastError(wait_result == WAIT_TIMEOUT ? ERROR_BUSY : ERROR_OPERATION_ABORTED);
        return 0;
    }
    return 1;
}

static int cancelled(void *context)
{
    const engine *e = (const engine *)context;
    return e->request->cancel_event &&
           WaitForSingleObject(e->request->cancel_event, 0) == WAIT_OBJECT_0;
}

static void progress(engine *e, const wchar_t *message)
{
    if (e->request->progress) e->request->progress(e->request->progress_context, message);
}

static void stage(engine *e, unsigned percent, const wchar_t *message)
{
    progress(e, message);
    if (e->request->stage) e->request->stage(e->request->progress_context, percent, message);
}

static void identity_progress(void *context, const wchar_t *message)
{
    progress((engine *)context, message);
}

static int fail(engine *e, int code, const char *message)
{
    e->result->exit_code = code;
    snprintf(e->result->message, sizeof(e->result->message), "%s", message);
    return 0;
}

static int win_fail(engine *e, int code, const char *message)
{
    char detail[1024];
    snprintf(detail, sizeof(detail), "%s (Windows error %lu)", message,
             (unsigned long)GetLastError());
    return fail(e, code, detail);
}

static int stop_if_cancelled(engine *e)
{
    if (!cancelled(e)) return 0;
    fail(e, MAT_EXIT_CANCELLED,
         e->result->destructive_started ?
         "Cancelled after the current backend command; target may be incomplete. No rollback was attempted." :
         "Cancelled before any destructive operation. A reserved identity, if any, remains consumed.");
    return 1;
}

static int make_path(engine *e, const wchar_t *name, wchar_t *path)
{
    if (wcslen(e->result->job_directory) + wcslen(name) + 2u >= MAT_PATH_CAP)
        return fail(e, MAT_EXIT_IO, "Job path is too long");
    swprintf(path, MAT_PATH_CAP, L"%ls\\%ls", e->result->job_directory, name);
    return 1;
}

static int safe_directory(const wchar_t *path, SECURITY_ATTRIBUTES *sa)
{
    DWORD attributes;
    if (!CreateDirectoryW(path, sa) && GetLastError() != ERROR_ALREADY_EXISTS) return 0;
    attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES &&
           (attributes & FILE_ATTRIBUTE_DIRECTORY) &&
           !(attributes & FILE_ATTRIBUTE_REPARSE_POINT);
}

static int create_job(engine *e)
{
    HANDLE token = NULL;
    DWORD token_size = 0;
    TOKEN_USER *user = NULL;
    LPWSTR sid = NULL, local = NULL;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    SECURITY_ATTRIBUTES sa;
    wchar_t sddl[512], directory[MAT_PATH_CAP], guid_text[64];
    GUID guid;
    int ok = 0;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) goto done;
    GetTokenInformation(token, TokenUser, NULL, 0, &token_size);
    if (!token_size || token_size > 65536u) goto done;
    user = (TOKEN_USER *)malloc(token_size);
    if (!user || !GetTokenInformation(token, TokenUser, user, token_size, &token_size) ||
        !ConvertSidToStringSidW(user->User.Sid, &sid)) goto done;
    if (wcslen(sid) > 400u) goto done;
    swprintf(sddl, 512, L"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;%ls)", sid);
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1,
                                                              &descriptor, NULL)) goto done;
    sa.nLength = sizeof(sa); sa.lpSecurityDescriptor = descriptor; sa.bInheritHandle = FALSE;
    if (FAILED(SHGetKnownFolderPath(&FOLDERID_LocalAppData, KF_FLAG_CREATE, NULL, &local)) ||
        !local || wcslen(local) + 128u >= MAT_PATH_CAP) goto done;
    if (GetFileAttributesW(local) & FILE_ATTRIBUTE_REPARSE_POINT) goto done;
    swprintf(directory, MAT_PATH_CAP, L"%ls\\MAT", local);
    if (!safe_directory(directory, &sa)) goto done;
    swprintf(directory, MAT_PATH_CAP, L"%ls\\MAT\\BootTool", local);
    if (!safe_directory(directory, &sa)) goto done;
    swprintf(directory, MAT_PATH_CAP, L"%ls\\MAT\\BootTool\\jobs", local);
    if (!safe_directory(directory, &sa)) goto done;
    if (FAILED(CoCreateGuid(&guid)) || !StringFromGUID2(&guid, guid_text, 64)) goto done;
    swprintf(e->result->job_directory, MAT_PATH_CAP, L"%ls\\%ls", directory, guid_text);
    /* Unique leaf must be newly created, never an existing path. */
    if (!CreateDirectoryW(e->result->job_directory, &sa)) goto done;
    e->directory_guard = CreateFileW(e->result->job_directory, FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (e->directory_guard == INVALID_HANDLE_VALUE) goto done;
    {
        BY_HANDLE_FILE_INFORMATION directory_information;
        if (!GetFileInformationByHandle(e->directory_guard, &directory_information) ||
            !(directory_information.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
            (directory_information.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)) goto done;
    }
    ok = 1;
done:
    if (descriptor) LocalFree(descriptor);
    if (sid) LocalFree(sid);
    if (local) CoTaskMemFree(local);
    free(user);
    if (token) CloseHandle(token);
    if (!ok) {
        e->result->job_directory[0] = 0;
        return win_fail(e, MAT_EXIT_IO, "Cannot create private, non-reparse job directory");
    }
    e->job_ready = 1;
    progress(e, L"Job files and preflight backups are retained in:");
    progress(e, e->result->job_directory);
    return 1;
}

static int extract_resource(engine *e, unsigned id, const wchar_t *name,
                            const char *expected_sha)
{
    HRSRC resource;
    HGLOBAL loaded;
    const void *bytes;
    DWORD size;
    char actual[65];
    wchar_t path[MAT_PATH_CAP];
    HANDLE guard;
    uint8_t *readback;
    LARGE_INTEGER actual_size;
    DWORD read_count;
    BY_HANDLE_FILE_INFORMATION information;
    resource = FindResourceW(NULL, MAKEINTRESOURCEW(id), RT_RCDATA);
    if (!resource || !(size = SizeofResource(NULL, resource)) ||
        !(loaded = LoadResource(NULL, resource)) || !(bytes = LockResource(loaded)))
        return win_fail(e, MAT_EXIT_INTERNAL, "Embedded pinned AVRDUDE payload is missing");
    if (strlen(expected_sha) != 64u) return fail(e, MAT_EXIT_INTERNAL, "Invalid compiled payload pin");
    mat_sha256_hex(bytes, size, actual);
    if (strcmp(actual, expected_sha)) return fail(e, MAT_EXIT_INTERNAL, "Embedded payload SHA-256 mismatch");
    if (!make_path(e, name, path)) return 0;
    if (!mat_win_write_new(path, bytes, size, &e->error))
        return fail(e, MAT_EXIT_IO, e->error.message);
    /* Hold an open read-only lease for the whole transaction: no replacement,
     * deletion or write sharing after the payload has been checked on disk. */
    guard = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                        FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (guard == INVALID_HANDLE_VALUE) return win_fail(e, MAT_EXIT_IO, "Cannot lock extracted backend payload");
    if (id == MAT_BACKEND_EXE_RESOURCE) e->exe_guard = guard; else e->conf_guard = guard;
    if (size > 64u * 1024u * 1024u || !GetFileSizeEx(guard, &actual_size) || actual_size.QuadPart != size ||
        !GetFileInformationByHandle(guard, &information) || information.nNumberOfLinks != 1u ||
        (information.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)))
        return fail(e, MAT_EXIT_IO, "Invalid extracted payload size/type/link count");
    readback = (uint8_t *)malloc(size);
    if (!readback) return fail(e, MAT_EXIT_INTERNAL, "Out of memory checking payload");
    if (!ReadFile(guard, readback, size, &read_count, NULL) || read_count != size) {
        free(readback); return win_fail(e, MAT_EXIT_IO, "Cannot verify extracted backend payload");
    }
    mat_sha256_hex(readback, size, actual); free(readback);
    if (strcmp(actual, expected_sha)) return fail(e, MAT_EXIT_IO, "Extracted payload SHA-256 mismatch");
    return 1;
}

static int known_usbasp(engine *e)
{
    mat_programmer_device selected;
    const char *port = e->usbasp_selected ? e->selected_usbasp.port : e->request->config.programmer_port;
    if (!mat_win_select_usbasp(port, &selected, &e->error)) return fail(e, MAT_EXIT_PREFLIGHT, e->error.message);
    if (e->usbasp_selected && (selected.vid != e->selected_usbasp.vid || selected.pid != e->selected_usbasp.pid))
        return fail(e, MAT_EXIT_PREFLIGHT, "USBasp identity changed during the transaction; stopped.");
    e->selected_usbasp = selected; e->usbasp_old_vid = selected.vid == 0x03eb; e->usbasp_selected = 1;
    return 1;
}

static int ascii_contains(const char *haystack, const char *needle)
{
    const char *p;
    size_t n = strlen(needle);
    for (p = haystack; *p; ++p) {
        size_t i;
        for (i = 0; i < n && p[i]; ++i) {
            unsigned char c = (unsigned char)p[i];
            if (c >= 'A' && c <= 'Z') c = (unsigned char)(c + ('a' - 'A'));
            if (c != (unsigned char)needle[i]) break;
        }
        if (i == n) return 1;
    }
    return 0;
}

static int log_bytes(engine *e, const char *data, DWORD length)
{
    DWORD count;
    if (!WriteFile(e->log, data, length, &count, NULL) || count != length)
        return win_fail(e, MAT_EXIT_IO, "Cannot preserve backend log");
    return 1;
}

static int run_backend(engine *e, const wchar_t *stage,
                        const wchar_t *const *operations, size_t operation_count)
{
    wchar_t *command = NULL;
    char *capture = NULL;
    wchar_t connection[160], rate[40], period[40], sck_mode[48], part[32];
    const mat_mcu_profile *profile=mat_find_mcu_profile(e->request->config.mcu);
    size_t used = 0, i, captured = 0;
    const wchar_t *base[18];
    size_t base_count = 0;
    HANDLE pipe_read = NULL, pipe_write = NULL, null_input = INVALID_HANDLE_VALUE, job = NULL;
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION process;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    HANDLE inherit[2];
    SIZE_T attribute_size = 0;
    DWORD exit_code = 0, available, count;
    ULONGLONG started;
    int success = 0, process_started = 0, cancellation_reported = 0, attributes_initialized = 0;
    memset(&startup, 0, sizeof(startup)); memset(&process, 0, sizeof(process));
    if (stop_if_cancelled(e)) return 0;
    if (!strcmp(e->request->config.programmer, "usbasp") && !known_usbasp(e)) return 0;
    command = (wchar_t *)calloc(COMMAND_CAP, sizeof(wchar_t));
    capture = (char *)malloc(BACKEND_LOG_LIMIT + 1u);
    if (!command || !capture) { fail(e, MAT_EXIT_INTERNAL, "Out of memory"); goto done; }
    if(!profile||!mat_win_utf8_to_wide(profile->avrdude_part,part,32)){fail(e,MAT_EXIT_CONFIG,"Unsupported selected MCU");goto done;}
    base[base_count++] = e->exe;
    base[base_count++] = L"-C"; base[base_count++] = L"avrdude.conf";
    base[base_count++] = L"-N"; base[base_count++] = L"-p"; base[base_count++] = part;
    base[base_count++] = L"-A"; /* exact lengths, including erased FF tails */
    base[base_count++] = L"-c";
    if (!strcmp(e->request->config.programmer, "usbasp")) {
        base[base_count++] = e->usbasp_old_vid ? L"mat_usbasp_oldvid" : L"usbasp";
        if (!mat_win_utf8_to_wide(e->selected_usbasp.port, connection, 160)) {
            fail(e, MAT_EXIT_CONFIG, "Invalid USBasp selector"); goto done;
        }
        base[base_count++] = L"-P"; base[base_count++] = connection;
        if (strcmp(e->usbasp_sck_mode, "legacy")) {
            swprintf(period, 40, L"%uHz", e->request->config.isp_sck_hz);
            base[base_count++] = L"-B"; base[base_count++] = period;
        }
        if (!mat_win_utf8_to_wide(e->usbasp_sck_mode, sck_mode + 8, 40)) {
            fail(e, MAT_EXIT_CONFIG, "Invalid USBasp SCK mode"); goto done;
        }
        memcpy(sck_mode, L"mat_sck=", 8u * sizeof(wchar_t));
        base[base_count++] = L"-x"; base[base_count++] = sck_mode;
    } else {
        base[base_count++] = !strcmp(e->request->config.programmer,"stk500v2") ? L"stk500v2" :
            !strcmp(e->request->config.programmer,"arduino_as_isp")&&!strcmp(e->request->config.arduino_variant,"native_usb") ? L"arduino" : L"stk500v1";
        if (!mat_win_utf8_to_wide(e->request->config.programmer_port, connection, 160)) {
            fail(e, MAT_EXIT_CONFIG, "Invalid programmer port encoding"); goto done;
        }
        swprintf(rate, 40, L"%u", e->request->config.programmer_baud);
        base[base_count++] = L"-P"; base[base_count++] = connection;
        base[base_count++] = L"-b"; base[base_count++] = rate;
        if(!strcmp(e->request->config.programmer,"stk500v2")){
            swprintf(period,40,L"%uHz",e->request->config.isp_sck_hz);base[base_count++]=L"-B";base[base_count++]=period;
        }
    }
    for (i = 0; i < base_count; ++i) if (!mat_quote_argument(command, COMMAND_CAP, &used, base[i])) goto command_too_long;
    for (i = 0; i < operation_count; ++i) if (!mat_quote_argument(command, COMMAND_CAP, &used, operations[i])) goto command_too_long;
    progress(e, stage);
    {
        char header[128];
        int length = snprintf(header, sizeof(header), "\r\n--- backend command %u ---\r\n", ++e->command_number);
        if (length <= 0 || !log_bytes(e, header, (DWORD)length)) goto done;
    }
    if (!CreatePipe(&pipe_read, &pipe_write, &sa, 0) ||
        !SetHandleInformation(pipe_read, HANDLE_FLAG_INHERIT, 0)) {
        win_fail(e, MAT_EXIT_IO, "Cannot create bounded backend capture pipe"); goto done;
    }
    null_input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (null_input == INVALID_HANDLE_VALUE) { win_fail(e, MAT_EXIT_IO, "Cannot open backend stdin"); goto done; }
    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_size);
    startup.lpAttributeList = (LPPROC_THREAD_ATTRIBUTE_LIST)malloc(attribute_size);
    if (!startup.lpAttributeList ||
        !InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &attribute_size)) {
        fail(e, MAT_EXIT_INTERNAL, "Cannot initialize restricted child handle inheritance"); goto done;
    }
    attributes_initialized = 1;
    inherit[0] = pipe_write; inherit[1] = null_input;
    if (!UpdateProcThreadAttribute(startup.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   inherit, sizeof(inherit), NULL, NULL)) {
        win_fail(e, MAT_EXIT_INTERNAL, "Cannot restrict child handle inheritance"); goto done;
    }
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = null_input;
    startup.StartupInfo.hStdOutput = pipe_write;
    startup.StartupInfo.hStdError = pipe_write;
    job = CreateJobObjectW(NULL, NULL);
    memset(&limits, 0, sizeof(limits));
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        win_fail(e, MAT_EXIT_INTERNAL, "Cannot create bounded backend job"); goto done;
    }
    if (!CreateProcessW(e->exe, command, NULL, NULL, TRUE,
                        CREATE_NO_WINDOW | CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT,
                        NULL, e->result->job_directory, &startup.StartupInfo, &process)) {
        win_fail(e, MAT_EXIT_PREFLIGHT, "Cannot start embedded AVRDUDE"); goto done;
    }
    process_started = 1;
    if (!AssignProcessToJobObject(job, process.hProcess)) {
        TerminateProcess(process.hProcess, MAT_EXIT_INTERNAL);
        win_fail(e, MAT_EXIT_INTERNAL, "Cannot contain backend process"); goto done;
    }
    if (ResumeThread(process.hThread) == (DWORD)-1) {
        win_fail(e, MAT_EXIT_INTERNAL, "Cannot resume backend process"); goto done;
    }
    CloseHandle(pipe_write); pipe_write = NULL;
    CloseHandle(null_input); null_input = INVALID_HANDLE_VALUE;
    started = GetTickCount64();
    for (;;) {
        int running;
        while (PeekNamedPipe(pipe_read, NULL, 0, NULL, &available, NULL) && available) {
            char chunk[4096];
            DWORD request_count = available > sizeof(chunk) ? (DWORD)sizeof(chunk) : available;
            if (!ReadFile(pipe_read, chunk, request_count, &count, NULL) || !count) break;
            if (captured + count > BACKEND_LOG_LIMIT) {
                fail(e, MAT_EXIT_IO, "Backend output exceeded 1 MiB; process terminated, target state uncertain"); goto done;
            }
            memcpy(capture + captured, chunk, count); captured += count;
            if (!log_bytes(e, chunk, count)) goto done;
        }
        running = WaitForSingleObject(process.hProcess, 50) == WAIT_TIMEOUT;
        if (cancelled(e) && !cancellation_reported) {
            progress(e, L"Cancellation pending: finishing the current backend command; no further step will start.");
            cancellation_reported = 1;
        }
        if (!running) {
            if (PeekNamedPipe(pipe_read, NULL, 0, NULL, &available, NULL) && available) continue;
            break;
        }
        if (GetTickCount64() - started > (e->request->operation==MAT_OPERATION_SIGNATURE?15000u:BACKEND_TIMEOUT_MS)) {
            fail(e, MAT_EXIT_PROGRAM, "Backend timeout; process terminated. Target may be incomplete; no rollback."); goto done;
        }
    }
    capture[captured] = 0;
    if (!FlushFileBuffers(e->log)) { win_fail(e, MAT_EXIT_IO, "Cannot flush backend log"); goto done; }
    if (!GetExitCodeProcess(process.hProcess, &exit_code)) { win_fail(e, MAT_EXIT_IO, "Cannot read backend exit status"); goto done; }
    if (stop_if_cancelled(e)) goto done;
    if (ascii_contains(capture, "cannot set sck") || ascii_contains(capture, "check for usbasp firmware update")) {
        fail(e, MAT_EXIT_PREFLIGHT, "USBasp did not accept the requested ISP SCK; update/replace programmer firmware. No fallback speed was assumed."); goto done;
    }
    if (exit_code != 0) {
        char detail[512];
        snprintf(detail, sizeof(detail), "AVRDUDE exited with code %lu. See retained backend.log; no automatic retry or rollback.",
                 (unsigned long)exit_code);
        fail(e, e->result->destructive_started ? MAT_EXIT_PROGRAM : MAT_EXIT_PREFLIGHT, detail);
        goto done;
    }
    if (!strcmp(e->request->config.programmer, "usbasp")) {
        int legacy = ascii_contains(capture, "mat_usbasp_sck=legacy;");
        int software = ascii_contains(capture, "mat_usbasp_sck=software;");
        unsigned actual_hz = 0;
        const char *marker = strstr(capture, "MAT_USBASP_SCK=software; selected_hz=");
        if (legacy == software ||
            (!strcmp(e->usbasp_sck_mode, "legacy") && !legacy) ||
            (!strcmp(e->usbasp_sck_mode, "software") && !software) ||
            (software && (!marker || sscanf(marker, "MAT_USBASP_SCK=software; selected_hz=%u", &actual_hz) != 1 ||
                          !actual_hz || actual_hz > e->request->config.isp_sck_hz))) {
            fail(e, MAT_EXIT_PREFLIGHT, "USBasp SCK mode/result is missing or inconsistent; stopped."); goto done;
        }
        if (!strcmp(e->usbasp_sck_mode, "auto"))
            progress(e, legacy ? L"USBasp auto-detected: legacy firmware. Fixed/jumper SCK; actual Hz unknown. Mode pinned for this job." :
                                L"USBasp auto-detected: software SCK supported. Mode pinned for this job.");
        strcpy(e->usbasp_sck_mode, legacy ? "legacy" : "software");
        strcpy(e->result->programmer_sck_mode, e->usbasp_sck_mode);
        e->result->programmer_sck_hz = actual_hz;
        if (software) {
            wchar_t rate_message[96];
            swprintf(rate_message, 96, L"USBasp selected ISP SCK: %u Hz.", actual_hz);
            progress(e, rate_message);
        }
    }
    success = 1;
    goto done;
command_too_long:
    fail(e, MAT_EXIT_INTERNAL, "Backend command exceeds safe length");
done:
    if (job) CloseHandle(job); /* kills a timed-out or otherwise failed child */
    if (process_started) {
        WaitForSingleObject(process.hProcess, 5000);
        CloseHandle(process.hProcess); CloseHandle(process.hThread);
    }
    if (startup.lpAttributeList) {
        if (attributes_initialized) DeleteProcThreadAttributeList(startup.lpAttributeList);
        free(startup.lpAttributeList);
    }
    if (pipe_read) CloseHandle(pipe_read);
    if (pipe_write) CloseHandle(pipe_write);
    if (null_input != INVALID_HANDLE_VALUE) CloseHandle(null_input);
    free(command); free(capture);
    return success;
}

static int read_exact(engine *e, const wchar_t *name, void *bytes, DWORD length)
{
    wchar_t path[MAT_PATH_CAP];
    HANDLE file;
    LARGE_INTEGER size;
    FILE_ATTRIBUTE_TAG_INFO attributes;
    DWORD count;
    int ok;
    if (!make_path(e, name, path)) return 0;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                       FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (file == INVALID_HANDLE_VALUE) return win_fail(e, MAT_EXIT_IO, "Cannot read backend output");
    ok = GetFileType(file) == FILE_TYPE_DISK &&
         GetFileInformationByHandleEx(file, FileAttributeTagInfo, &attributes, sizeof(attributes)) &&
         !(attributes.FileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) &&
         GetFileSizeEx(file, &size) && size.QuadPart == length &&
         ReadFile(file, bytes, length, &count, NULL) && count == length;
    CloseHandle(file);
    if (!ok) return fail(e, MAT_EXIT_VERIFY, "Backend output has wrong length/type or cannot be read completely");
    return 1;
}

static int snapshot(engine *e, const wchar_t *prefix, target_snapshot *state)
{
    static const wchar_t *const memories[] = { L"signature", L"flash", L"eeprom", L"lfuse", L"hfuse", L"lock" };
    const mat_mcu_profile *mcu = mat_find_mcu_profile(e->request->config.mcu);
    wchar_t specifications[6][128], filenames[6][80], message[256];
    const wchar_t *arguments[12];
    unsigned i;
    if (!mcu || mcu->flash_bytes > sizeof(state->flash) || mcu->eeprom_bytes > sizeof(state->eeprom))
        return fail(e, MAT_EXIT_CONFIG, "Unsupported target memory geometry");
    /* Deterministic unused capacity makes the legacy programmer's repeated
     * whole-snapshot comparison independent of allocation contents. */
    memset(state, 0, sizeof(*state));
    for (i = 0; i < 6u; ++i) {
        swprintf(filenames[i], 80, L"%ls_%ls.bin", prefix, memories[i]);
        swprintf(specifications[i], 128, L"%ls:r:%ls:r", memories[i], filenames[i]);
        arguments[2u * i] = L"-U"; arguments[2u * i + 1u] = specifications[i];
    }
    swprintf(message, 256, L"Reading signature, all %u Flash bytes, all %u EEPROM bytes and fuse/lock bytes...",
             mcu->flash_bytes, mcu->eeprom_bytes);
    if (!run_backend(e, message, arguments, 12)) return 0;
    if (!read_exact(e, filenames[0], state->signature, 3) ||
        !read_exact(e, filenames[1], state->flash, mcu->flash_bytes) ||
        !read_exact(e, filenames[2], state->eeprom, mcu->eeprom_bytes) ||
        !read_exact(e, filenames[3], &state->lfuse, 1) ||
        !read_exact(e, filenames[4], &state->hfuse, 1) ||
        !read_exact(e, filenames[5], &state->lock, 1)) return 0;
    if (memcmp(state->signature, mcu->signature, sizeof(state->signature))) {
        char mismatch[256];
        snprintf(mismatch, sizeof(mismatch), "Device signature does not match selected %s (expected %02X %02X %02X); override is forbidden",
                 mcu->name, mcu->signature[0], mcu->signature[1], mcu->signature[2]);
        return fail(e, MAT_EXIT_PREFLIGHT, mismatch);
    }
    return 1;
}

#include "image_compare.h"

static int save_expected(engine *e, const mat_image *image)
{
    wchar_t path[MAT_PATH_CAP];
    char manifest[1024];
    int n;
    if (!make_path(e, L"expected_flash.bin", path)) return 0;
    if (!mat_win_write_new(path, image->flash, image->flash_bytes, &e->error))
        return fail(e, MAT_EXIT_IO, e->error.message);
    if (!make_path(e, L"expected_eeprom.bin", path)) return 0;
    if (!mat_win_write_new(path, image->eeprom, image->eeprom_bytes, &e->error))
        return fail(e, MAT_EXIT_IO, e->error.message);
    n = snprintf(manifest, sizeof(manifest),
        "{\"tool\":\"%s\",\"bootloader\":\"%s\",\"backend\":\"%s\","
        "\"mcu\":\"%s\",\"flash_bytes\":%u,\"eeprom_bytes\":%u,\"boot_start\":%u,\"page_bytes\":%u,"
        "\"device_id\":\"%06X\",\"flash_sha256\":\"%s\",\"eeprom_sha256\":\"%s\","
        "\"lfuse\":%u,\"hfuse\":%u,\"lock\":239,\"identity_reserved\":%s,"
        "\"reserved_full_slot\":%llu,\"reserved_cycle\":%llu}\n",
        MAT_TOOL_VERSION, e->request->config.bootloader_version, MAT_BACKEND_VERSION,
        e->request->config.mcu, image->flash_bytes, image->eeprom_bytes, image->boot_start, image->page_bytes, image->device_id,
        image->flash_sha256, image->eeprom_sha256, image->lfuse, image->hfuse,
        e->result->identity_reserved ? "true" : "false",
        (unsigned long long)e->result->reserved_slot, (unsigned long long)e->result->reserved_cycle);
    if (n < 0 || (size_t)n >= sizeof(manifest)) return fail(e, MAT_EXIT_INTERNAL, "Manifest overflow");
    if (!make_path(e, L"expected.json", path)) return 0;
    if (!mat_win_write_new(path, manifest, (size_t)n, &e->error))
        return fail(e, MAT_EXIT_IO, e->error.message);
    return 1;
}

static void final_report(engine *e)
{
    wchar_t path[MAT_PATH_CAP];
    char report[1500];
    int n;
    mat_error ignored;
    if (!e->job_ready || !*e->result->job_directory) return;
    n = snprintf(report, sizeof(report),
        "exit_code=%d\nidentity_reservation=%s\ndevice_id=%06X\ndestructive_started=%d\nprogrammer_sck_mode=%s\nprogrammer_sck_hz=%u\n%s\n"
        "Cancellation and failure do not imply rollback or an intact application.\n",
        e->result->exit_code, e->result->identity_reserved ? "confirmed" :
            (e->result->identity_reservation_uncertain ? "uncertain_may_have_been_consumed" : "not_attempted"), e->result->device_id,
        e->result->destructive_started, e->result->programmer_sck_mode,
        e->result->programmer_sck_hz, e->result->message);
    if (n > 0 && (size_t)n < sizeof(report) && make_path(e, L"result.txt", path) &&
        !mat_win_write_new(path, report, (size_t)n, &ignored)) {
        progress(e, L"WARNING: final result report could not be saved. Preserve the displayed result and existing job files.");
        if (e->result->exit_code == MAT_EXIT_OK)
            fail(e, MAT_EXIT_IO, "Target verification passed, but the final job report could not be saved");
    }
}

#include "factory_sequence.h"

int mat_win_run(const mat_win_request *request, mat_win_result *result)
{
    engine *e;
    target_snapshot *state;
    mat_image *image;
    mat_identity identity;
    wchar_t path[MAT_PATH_CAP], id_message[80];
    int reserved;
    HRESULT com = E_FAIL;
    if (!result) return MAT_EXIT_INTERNAL;
    memset(result, 0, sizeof(*result));
    result->exit_code = MAT_EXIT_INTERNAL;
    if (!request) { strcpy(result->message, "Missing programming request"); return result->exit_code; }
    e = (engine *)calloc(1, sizeof(*e));
    state = (target_snapshot *)malloc(sizeof(*state));
    image = (mat_image *)malloc(sizeof(*image));
    if (!e || !state || !image) {
        snprintf(result->message, sizeof(result->message), "Out of memory");
        free(e); free(state); free(image); return result->exit_code;
    }
    e->request = request; e->result = result; e->log = INVALID_HANDLE_VALUE;
    if (!mat_validate_config(&request->config, request->operation == MAT_OPERATION_PROGRAM || request->operation == MAT_OPERATION_VERIFY, &e->error)) {
        fail(e, MAT_EXIT_CONFIG, e->error.message); goto done;
    }
    if (request->operation == MAT_OPERATION_PROGRAM && !request->erase_confirmed) {
        fail(e, MAT_EXIT_USAGE, "Explicit complete Flash/EEPROM erasure confirmation is required"); goto done;
    }
    if (request->operation != MAT_OPERATION_PROGRAM && request->operation != MAT_OPERATION_VERIFY &&
        request->operation != MAT_OPERATION_PROBE && request->operation != MAT_OPERATION_SIGNATURE) {
        fail(e, MAT_EXIT_USAGE, "Unknown operation"); goto done;
    }
    if (request->operation == MAT_OPERATION_VERIFY && request->verify_id &&
        !mat_generate_image(&request->config, request->verify_id, image, &e->error)) {
        fail(e, MAT_EXIT_CONFIG, e->error.message); goto done;
    }
    strcpy(e->usbasp_sck_mode, request->config.usbasp_sck_mode);
    if (stop_if_cancelled(e)) goto done;
    com = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (FAILED(com) && com != RPC_E_CHANGED_MODE) {
        fail(e, MAT_EXIT_INTERNAL, "Cannot initialize COM for the Windows job filesystem"); goto done;
    }
    if (!acquire_hardware_mutex(e)) {
        win_fail(e, MAT_EXIT_PREFLIGHT, "Another MAT provisioning/verification transaction is active, abandoned, or inaccessible"); goto done;
    }
    stage(e, 3, L"Preparing job and programmer...");
    if (!create_job(e)) goto done;
    if (!make_path(e, L"configuration.json", path)) goto done;
    if (!mat_win_save_config(path, &request->config, 0, &e->error)) {
        fail(e, MAT_EXIT_IO, e->error.message); goto done;
    }
    if (!extract_resource(e, MAT_BACKEND_EXE_RESOURCE, L"avrdude.exe", MAT_BACKEND_EXE_SHA256) ||
        !extract_resource(e, MAT_BACKEND_CONF_RESOURCE, L"avrdude.conf", MAT_BACKEND_CONF_SHA256) ||
        !make_path(e, L"avrdude.exe", e->exe) || !make_path(e, L"backend.log", path)) goto done;
    e->log = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW,
                         FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH, NULL);
    if (e->log == INVALID_HANDLE_VALUE) { win_fail(e, MAT_EXIT_IO, "Cannot create backend log"); goto done; }
    if(request->operation==MAT_OPERATION_SIGNATURE) {
        const wchar_t *read_signature_only[]={L"-n"};
        if(run_backend(e,L"Checking selected MCU signature only; no memory writes...",read_signature_only,1)) {
            result->exit_code=MAT_EXIT_OK;
            strcpy(result->message,"Selected MCU family signature confirmed by AVRDUDE. No ID reservation or target writes.");
        }
        goto done;
    }
    stage(e, 8, L"Preflight: reading complete target backup...");
    if (!snapshot(e, L"before", state)) goto done;
    if ((state->lock & 0x03u) != 0x03u) {
        fail(e, MAT_EXIT_PREFLIGHT,
            "Target general lock bits LB1/LB2 are programmed; readback may be protected/fictitious. This release refuses before ID reservation or erasure.");
        goto done;
    }
    if (!strcmp(e->usbasp_sck_mode, "legacy") && !strcmp(request->config.programmer, "usbasp")) {
        target_snapshot *second = (target_snapshot *)malloc(sizeof(*second));
        int stable;
        if (!second) { fail(e, MAT_EXIT_INTERNAL, "Out of memory checking legacy USBasp stability"); goto done; }
        progress(e, L"Legacy USBasp: repeating the complete read in a new connection before any ID reservation or target write.");
        stage(e, 18, L"Legacy USBasp: checking repeated read stability...");
        stable = snapshot(e, L"legacy_check", second);
        if (stable && memcmp(state, second, sizeof(*state)))
            stable = fail(e, MAT_EXIT_PREFLIGHT, "Legacy USBasp repeated read differs; check Slow SCK jumper, wiring and target clock. No target writes.");
        free(second);
        if (!stable) goto done;
    }
    if (request->operation == MAT_OPERATION_PROBE) {
        result->exit_code = MAT_EXIT_OK;
        if(!strcmp(request->config.programmer,"usbasp"))
            snprintf(result->message, sizeof(result->message),
                 "USBasp check passed: selected %s signature, full Flash/EEPROM/fuses read. SCK mode=%s%s. No ID reserved, no target writes.",
                 request->config.mcu, e->usbasp_sck_mode, !strcmp(e->usbasp_sck_mode, "legacy") ? "; fixed/jumper clock, actual Hz unknown; repeated read identical" : "");
        else
            snprintf(result->message,sizeof(result->message),
                 "%s check passed at %s, %u baud: selected %s signature, full Flash/EEPROM/fuses read. No ID reserved, no target writes.",
                 request->config.programmer,request->config.programmer_port,request->config.programmer_baud,request->config.mcu);
        goto done;
    }
    if (request->operation == MAT_OPERATION_VERIFY) {
        result->device_id = request->verify_id;
        if(!result->device_id) {
            if(!mat_read_image_id(&request->config,state->flash,mat_find_mcu_profile(request->config.mcu)->flash_bytes,&result->device_id,&e->error)) {
                fail(e,MAT_EXIT_VERIFY,e->error.message);goto done;
            }
            if(!mat_generate_image(&request->config,result->device_id,image,&e->error)) {fail(e,MAT_EXIT_VERIFY,e->error.message);goto done;}
            swprintf(id_message,80,L"Verify: read existing device ID %06X from bootloader.",result->device_id);progress(e,id_message);
        }
        stage(e, 85, L"Verify: comparing complete factory image...");
        if (!save_expected(e, image) || !compare_image(e, state, image, 1)) goto done;
        result->exit_code = MAT_EXIT_OK;
        strcpy(result->message, "Verified exact factory image: Flash, EEPROM, fuses and lock bits. No target writes.");
        goto done;
    }
    if (stop_if_cancelled(e)) goto done;
    stage(e, 24, L"Preflight complete. Reserving an identity from actual UTC time...");
    result->identity_reservation_uncertain = 1;
    reserved = mat_win_reserve_identity(&identity, cancelled, identity_progress, e, &e->error);
    if (reserved <= 0) {
        fail(e, reserved == 0 ? MAT_EXIT_CANCELLED : MAT_EXIT_IO,
             reserved == 0 ? "Identity reservation cancelled; no target writes. The slot may already have been durably consumed." : e->error.message);
        goto done;
    }
    result->identity_reserved = 1; result->identity_reservation_uncertain = 0;
    result->device_id = identity.device_id;
    result->reserved_slot = identity.slot; result->reserved_cycle = identity.cycle;
    swprintf(id_message, 80, L"Reserved device ID: %06X (consumed even if programming fails)", identity.device_id);
    progress(e, id_message);
    if (!mat_generate_image(&request->config, identity.device_id, image, &e->error)) {
        fail(e, MAT_EXIT_CONFIG, e->error.message); goto done;
    }
    if (!save_expected(e, image) || stop_if_cancelled(e)) goto done;
    result->destructive_started = 1;
    if (!factory_write_verify(e, state, image)) goto done;
    result->exit_code = MAT_EXIT_OK;
    strcpy(result->message, "Programmed and verified all Flash/EEPROM bytes and fuses; boot protection EF verified last.");
done:
    if (e->log != INVALID_HANDLE_VALUE) { FlushFileBuffers(e->log); CloseHandle(e->log); }
    final_report(e);
    if (e->exe_guard && e->exe_guard != INVALID_HANDLE_VALUE) CloseHandle(e->exe_guard);
    if (e->conf_guard && e->conf_guard != INVALID_HANDLE_VALUE) CloseHandle(e->conf_guard);
    if(request->operation==MAT_OPERATION_SIGNATURE&&e->job_ready) {
        /* Only disposable, pinned payload copies created by this signature job.
         * Keep configuration, backend log and result; no backup data is deleted. */
        swprintf(path,MAT_PATH_CAP,L"%ls\\avrdude.exe",result->job_directory);DeleteFileW(path);
        swprintf(path,MAT_PATH_CAP,L"%ls\\avrdude.conf",result->job_directory);DeleteFileW(path);
    }
    if (e->directory_guard && e->directory_guard != INVALID_HANDLE_VALUE) CloseHandle(e->directory_guard);
    if (e->owns_hardware_mutex) ReleaseMutex(e->hardware_mutex);
    if (e->hardware_mutex) CloseHandle(e->hardware_mutex);
    if (SUCCEEDED(com)) CoUninitialize();
    free(state); free(image); free(e);
    return result->exit_code;
}

/* A sign-on identifies the programmer; this separate read-only operation
 * identifies its connected target. AVRDUDE checks the selected part signature
 * before returning success. No -F, -e or memory-write operations are used. */
int mat_win_check_target(const mat_programmer_device *device,const char *mcu,HANDLE cancel_event,mat_error *error)
{
    mat_win_request request;mat_win_result *result;int code;
    if(!mat_find_mcu_profile(mcu)){snprintf(error->message,sizeof(error->message),"Unsupported selected MCU");return -1;}
    result=(mat_win_result*)calloc(1,sizeof(*result));
    if(!result){snprintf(error->message,sizeof(error->message),"Cannot allocate target signature result");return -1;}
    memset(&request,0,sizeof(request));mat_config_defaults(&request.config);
    if(!mat_config_set_mcu(&request.config,mcu,error)){free(result);return -1;}
    strcpy(request.config.programmer,device->type);strcpy(request.config.programmer_port,device->port);
    if(device->serial_baud)request.config.programmer_baud=device->serial_baud;
    strcpy(request.config.arduino_variant,device->native_usb?"native_usb":"classic");
    request.operation=MAT_OPERATION_SIGNATURE;request.cancel_event=cancel_event;
    code=mat_win_run(&request,result);
    snprintf(error->message,sizeof(error->message),"%.500s",result->message);free(result);
    return code==MAT_EXIT_OK?1:code==MAT_EXIT_CANCELLED?-1:0;
}
