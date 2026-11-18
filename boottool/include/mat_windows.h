#ifndef MAT_WINDOWS_H
#define MAT_WINDOWS_H

#ifdef _WIN32
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include "mat_boottool.h"

#define MAT_PATH_CAP 32768u
#define MAT_BACKEND_EXE_RESOURCE 501
#define MAT_BACKEND_CONF_RESOURCE 502

enum {
    MAT_EXIT_OK = 0,
    MAT_EXIT_USAGE = 2,
    MAT_EXIT_CONFIG = 3,
    MAT_EXIT_IO = 4,
    MAT_EXIT_PREFLIGHT = 5,
    MAT_EXIT_PROGRAM = 6,
    MAT_EXIT_VERIFY = 7,
    MAT_EXIT_CANCELLED = 8,
    MAT_EXIT_INTERNAL = 9
};

typedef enum { MAT_OPERATION_PROGRAM, MAT_OPERATION_VERIFY, MAT_OPERATION_PROBE, MAT_OPERATION_SIGNATURE } mat_operation;
typedef void (*mat_stage_fn)(void *context, unsigned percent, const wchar_t *stage);

#define MAT_PROGRAMMER_LIMIT 32u
typedef struct {
    char type[24], port[128];
    wchar_t label[256];
    unsigned vid, pid, serial_baud;
    int native_usb;
    int target_checked, target_matches;
    int signature_valid;
    uint8_t signature[3]; /* observed, even when the selected part differs */
    DWORD connection_error;
    wchar_t instance_id[256];
    DWORD identity_ms, target_ms;
} mat_programmer_device;
typedef struct {
    mat_programmer_device devices[MAT_PROGRAMMER_LIMIT];
    unsigned count;
    wchar_t diagnostics[2048];
    wchar_t trace[4096];
} mat_programmer_list;
int mat_win_probe_serial(const wchar_t *port,int native_usb,HANDLE cancel,mat_programmer_device *device);
int mat_win_probe_serial_fast(const wchar_t *port,int native_usb,HANDLE cancel,mat_programmer_device *device,unsigned preferred_baud);
void mat_win_remember_programmer(const mat_programmer_device *device);
int mat_win_discover_programmers(mat_programmer_list *list, int usb_only, HANDLE cancel_event, mat_error *error);
int mat_win_discover_for_mcu(mat_programmer_list *list, const char *mcu, HANDLE cancel_event, mat_error *error);
int mat_win_find_for_mcu(mat_programmer_list *list,const char *mcu,HANDLE cancel_event,mat_error *error);
int mat_win_choose_programmer(HWND parent, const mat_programmer_list *list);
int mat_win_select_usbasp(const char *port, mat_programmer_device *device, mat_error *error);

typedef struct {
    mat_config config;
    mat_operation operation;
    uint32_t verify_id; /* zero: read existing ID from bootloader; never reserve a new ID */
    int erase_confirmed;
    HANDLE cancel_event;
    mat_progress_fn progress;
    mat_stage_fn stage;
    void *progress_context;
} mat_win_request;

typedef struct {
    int exit_code;
    int identity_reserved;
    int identity_reservation_uncertain;
    int destructive_started;
    uint32_t device_id;
    uint64_t reserved_slot, reserved_cycle;
    char programmer_sck_mode[16];
    unsigned programmer_sck_hz; /* zero means unknown fixed/jumper clock */
    int signature_valid;
    uint8_t signature[3];
    wchar_t job_directory[MAT_PATH_CAP];
    char message[1024];
} mat_win_result;

int mat_win_read_config(const wchar_t *path, mat_config *config, mat_error *error);
int mat_win_save_config(const wchar_t *path, const mat_config *config,
                        int replace_existing, mat_error *error);
int mat_win_write_new(const wchar_t *path, const void *bytes, size_t length,
                      mat_error *error);
int mat_win_utf8_to_wide(const char *text, wchar_t *output, size_t capacity);
int mat_win_wide_to_utf8(const wchar_t *text, char *output, size_t capacity);
int mat_win_run(const mat_win_request *request, mat_win_result *result);
int mat_win_check_target(mat_programmer_device *device,const char *mcu,HANDLE cancel_event,mat_error *error);
int mat_win_cli(int argc, wchar_t **argv);
int mat_win_gui(HINSTANCE instance);
void mat_win_console_write(HANDLE stream, const wchar_t *message);

#endif
#endif
