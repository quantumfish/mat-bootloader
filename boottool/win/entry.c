#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include "target_policy.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

static HANDLE cli_cancel_event;

static BOOL WINAPI console_control(DWORD event)
{
    if (event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT) {
        if (cli_cancel_event) SetEvent(cli_cancel_event);
        return TRUE;
    }
    return FALSE;
}

static void cli_progress(void *context, const wchar_t *message)
{
    (void)context;
    mat_win_console_write(GetStdHandle(STD_ERROR_HANDLE), message);
    mat_win_console_write(GetStdHandle(STD_ERROR_HANDLE), L"\r\n");
}

static int cli_error(int code, const char *message)
{
    wchar_t wide[2048];
    if (!mat_win_utf8_to_wide(message, wide, 2048)) wcscpy(wide, L"Invalid UTF-8 error message");
    cli_progress(NULL, wide);
    return code;
}

static int parse_id(const wchar_t *text, uint32_t *id)
{
    wchar_t *end;
    unsigned long value;
    size_t length = wcslen(text), i;
    if (!length || length > 6u) return 0;
    for (i = 0; i < length; ++i)
        if (!((text[i] >= L'0' && text[i] <= L'9') ||
              (text[i] >= L'a' && text[i] <= L'f') ||
              (text[i] >= L'A' && text[i] <= L'F'))) return 0;
    errno = 0; value = wcstoul(text, &end, 16);
    if (errno || *end || value == 0 || value >= 0xfffffful) return 0;
    *id = (uint32_t)value; return 1;
}

static int generate_test(const mat_config *config, uint32_t id, const wchar_t *prefix)
{
    const size_t hex_capacity = MAT_MAX_FLASH_BYTES * 3u + 1024u;
    mat_image *image = (mat_image *)malloc(sizeof(*image));
    char *hex = (char *)malloc(hex_capacity);
    wchar_t *path = (wchar_t *)malloc(MAT_PATH_CAP * sizeof(wchar_t));
    mat_error error;
    int code = MAT_EXIT_IO;
    if (!image || !hex || !path) { code = cli_error(MAT_EXIT_INTERNAL, "Out of memory"); goto done; }
    if (wcslen(prefix) + 32u >= MAT_PATH_CAP) { code = cli_error(MAT_EXIT_USAGE, "Output prefix is too long"); goto done; }
    if (!mat_generate_image(config, id, image, &error)) { code = cli_error(MAT_EXIT_CONFIG, error.message); goto done; }
    swprintf(path, MAT_PATH_CAP, L"%ls.flash.hex", prefix);
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) { code = cli_error(MAT_EXIT_IO, "Flash output already exists; no overwrite"); goto done; }
    swprintf(path, MAT_PATH_CAP, L"%ls.eeprom.hex", prefix);
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) { code = cli_error(MAT_EXIT_IO, "EEPROM output already exists; no overwrite"); goto done; }
    if (!mat_ihex_encode(image->flash, image->flash_bytes, 0, hex, hex_capacity, &error)) {
        code = cli_error(MAT_EXIT_INTERNAL, error.message); goto done;
    }
    swprintf(path, MAT_PATH_CAP, L"%ls.flash.hex", prefix);
    if (!mat_win_write_new(path, hex, strlen(hex), &error)) { code = cli_error(MAT_EXIT_IO, error.message); goto done; }
    if (!mat_ihex_encode(image->eeprom, image->eeprom_bytes, 0, hex, hex_capacity, &error)) {
        code = cli_error(MAT_EXIT_INTERNAL, error.message); goto done;
    }
    swprintf(path, MAT_PATH_CAP, L"%ls.eeprom.hex", prefix);
    if (!mat_win_write_new(path, hex, strlen(hex), &error)) { code = cli_error(MAT_EXIT_IO, error.message); goto done; }
    mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),
        L"TEST images generated. Identity was NOT reserved; no hardware was accessed.\r\n");
    code = MAT_EXIT_OK;
done:
    free(image); free(hex); free(path); return code;
}

int mat_win_cli(int argc, wchar_t **argv)
{
    const wchar_t *command, *config_path = NULL, *id_text = NULL, *output = NULL;
    int i, yes = 0, code, upgraded = 0;
    mat_config config;
    mat_error error;
    uint32_t id = 0;
    mat_win_request request;
    mat_win_result *result;
    wchar_t line[2048];
    if (argc == 2 && (!wcscmp(argv[1], L"--help") || !wcscmp(argv[1], L"-h"))) {
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),
            L"MAT BootTool: AVR factory bootloader installer\r\n"
            L"No arguments / --gui: graphical interface\r\n"
            L"validate --config FILE\r\n"
            L"plan --config FILE\r\n"
            L"find-programmer [--mcu MCU] (first matching target, no writes)\r\n"
            L"list-programmers [--mcu MCU] (identify programmers and check selected MCU signatures, no writes)\r\n"
            L"MCU: atmega8l, atmega16/16l/16a, atmega88/88p, atmega168/168p, atmega328/328p\r\n"
            L"probe --config FILE (read-only preflight, no ID reservation)\r\n"
            L"generate-test --config FILE --id HEX6 --output PREFIX\r\n"
            L"program --config FILE --yes-erase\r\n"
            L"verify --config FILE [--id HEX6] (default: read ID from bootloader)\r\n"
            L"program replaces ALL Flash and EEPROM, including an existing application.\r\n"
            L"verify compares the exact factory image, not a later uploaded application.\r\n"
            L"Ctrl+C requests cancellation after the current backend command.\r\n"
            L"Exit codes: 0 OK; 2 usage; 3 configuration; 4 file/journal; 5 preflight;\r\n"
            L"6 programming; 7 verification; 8 cancelled; 9 internal error.\r\n");
        return MAT_EXIT_OK;
    }
    if (argc < 2) return cli_error(MAT_EXIT_USAGE, "Missing command; use --help");
    command = argv[1];
    if(!wcscmp(command,L"list-programmers")||!wcscmp(command,L"find-programmer")) {
        mat_programmer_list list;unsigned n;char mcu[24]="atmega8l";
        if(argc!=2 && (argc!=4 || wcscmp(argv[2],L"--mcu") || !mat_win_wide_to_utf8(argv[3],mcu,sizeof(mcu))))
            return cli_error(MAT_EXIT_USAGE,"Programmer discovery accepts only optional --mcu MCU");
        if(!mat_find_mcu_profile(mcu)) return cli_error(MAT_EXIT_CONFIG,"Unsupported selected MCU");
        if(!(wcscmp(command,L"find-programmer")?mat_win_discover_for_mcu:mat_win_find_for_mcu)(&list,mcu,NULL,&error)) return cli_error(MAT_EXIT_PREFLIGHT,error.message);
        for(n=0;n<list.count;++n){mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),list.devices[n].label);mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),L"\r\n");}
        {unsigned candidates[MAT_PROGRAMMER_LIMIT],matches=mat_target_candidates(&list,candidates);
         if(matches==1){mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),L"Automatic choice: ");mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),list.devices[candidates[0]].label);mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),L"\r\n");}
         else if(list.count)mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),matches?L"Multiple matching targets: choose one in the GUI.\r\n":L"No matching selected MCU detected.\r\n");}
        if(*list.trace)mat_win_console_write(GetStdHandle(STD_ERROR_HANDLE),list.trace);
        if(*list.diagnostics)mat_win_console_write(GetStdHandle(STD_ERROR_HANDLE),list.diagnostics);
        if(!list.count) mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE),L"No USBasp, STK500 or ArduinoISP identified.\r\n");
        return MAT_EXIT_OK;
    }
    if (wcscmp(command, L"validate") && wcscmp(command, L"plan") &&
        wcscmp(command, L"generate-test") && wcscmp(command, L"program") && wcscmp(command, L"verify") && wcscmp(command, L"probe"))
        return cli_error(MAT_EXIT_USAGE, "Unknown command; use --help");
    for (i = 2; i < argc; ++i) {
        if (!wcscmp(argv[i], L"--yes-erase")) {
            if (yes) return cli_error(MAT_EXIT_USAGE, "Duplicate --yes-erase");
            yes = 1;
        } else {
            const wchar_t **destination;
            if (!wcscmp(argv[i], L"--config")) destination = &config_path;
            else if (!wcscmp(argv[i], L"--id")) destination = &id_text;
            else if (!wcscmp(argv[i], L"--output")) destination = &output;
            else return cli_error(MAT_EXIT_USAGE, "Unknown option; no arbitrary AVRDUDE arguments are accepted");
            if (*destination || i + 1 >= argc) return cli_error(MAT_EXIT_USAGE, "Missing or repeated option value");
            *destination = argv[++i];
        }
    }
    if (!config_path) return cli_error(MAT_EXIT_USAGE, "--config FILE is required");
    if (!wcscmp(command, L"program")) {
        if (!yes || id_text || output) return cli_error(MAT_EXIT_USAGE, "program requires --yes-erase and forbids supplied IDs/output overrides");
    } else if (!wcscmp(command, L"verify")) {
        if (yes || output) return cli_error(MAT_EXIT_USAGE, "verify does not accept erase/output options");
    } else if (!wcscmp(command, L"generate-test")) {
        if (yes || !output || !id_text) return cli_error(MAT_EXIT_USAGE, "generate-test requires --id HEX6 and --output PREFIX");
    } else if (yes || id_text || output) return cli_error(MAT_EXIT_USAGE, "Unexpected operation-specific options");
    if (id_text && !parse_id(id_text, &id)) return cli_error(MAT_EXIT_USAGE, "ID must contain 1 to 6 hexadecimal digits, without 0x prefix");
    if (!mat_win_read_config(config_path, &config, &error)) return cli_error(MAT_EXIT_CONFIG, error.message);
    if (!mat_config_upgrade_known_boot_metadata(&config, &upgraded, &error)) return cli_error(MAT_EXIT_CONFIG, error.message);
    if (upgraded) cli_progress(NULL,L"Recognized legacy profile upgraded to the current BootTool 0.5 bootloader; board settings preserved. The JSON file was not changed.");
    if (!mat_validate_config(&config, 0, &error)) return cli_error(MAT_EXIT_CONFIG, error.message);
    if (!wcscmp(command, L"validate")) {
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), L"Configuration valid; no hardware or identity journal accessed.\r\n");
        return MAT_EXIT_OK;
    }
    if (!wcscmp(command, L"plan")) {
        const mat_mcu_profile *mcu=mat_find_mcu_profile(config.mcu);
        wchar_t name[24],extended[40]=L"",de_description[48];mat_win_utf8_to_wide(config.mcu,name,24);
        if(mcu->has_efuse)swprintf(extended,40,L" Extended=%02X",config.efuse);
        if(config.de_enabled)swprintf(de_description,48,L"DE/RE P%lc%u",(wint_t)config.de.port,config.de.bit);
        else wcscpy(de_description,L"DE/RE unused");
        swprintf(line, 2048,
            L"OFFLINE PLAN - no hardware or identity reservation\r\n"
            L"Target %ls; Flash %u bytes; boot %u bytes at 0x%04X; page %u bytes; EEPROM %u bytes\r\n"
            L"Clock %lu Hz; serial %u baud; %ls; EEPROM[0]=%u\r\n"
            L"Derived/config-checked fuses LF=%02X HF=%02X%ls; final lock EF\r\n"
            L"Read-only preflight -> actual UTC ID reservation -> chip erase -> full memories\r\n"
            L"-> supported extended fuse -> HF fuse -> LF/clock fuse -> full readback -> lock EF -> lock readback\r\n"
            L"Existing application/data are REPLACED, not restored. Program includes mandatory full Verify.\r\n",
            name,mcu->flash_bytes,mcu->boot_bytes,mcu->boot_start,mcu->page_bytes,mcu->eeprom_bytes,
            (unsigned long)config.cpu_hz, config.rs485_baud, de_description,
            config.bus_address, config.lfuse, config.hfuse,extended);
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), line);
        return MAT_EXIT_OK;
    }
    if (!wcscmp(command, L"generate-test")) return generate_test(&config, id, output);
    result = (mat_win_result *)calloc(1, sizeof(*result));
    if (!result) return cli_error(MAT_EXIT_INTERNAL, "Out of memory");
    memset(&request, 0, sizeof(request));
    request.config = config;
    request.operation = !wcscmp(command, L"program") ? MAT_OPERATION_PROGRAM :
                        !wcscmp(command, L"probe") ? MAT_OPERATION_PROBE : MAT_OPERATION_VERIFY;
    request.verify_id = id; request.erase_confirmed = yes; request.progress = cli_progress;
    request.cancel_event = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!request.cancel_event) { free(result); return cli_error(MAT_EXIT_INTERNAL, "Cannot create cancellation event"); }
    cli_cancel_event = request.cancel_event;
    if (!SetConsoleCtrlHandler(console_control, TRUE)) {
        cli_cancel_event = NULL;
        CloseHandle(request.cancel_event);
        free(result);
        return cli_error(MAT_EXIT_INTERNAL, "Cannot install deferred Ctrl+C cancellation; no hardware operation started");
    }
    code = mat_win_run(&request, result);
    SetConsoleCtrlHandler(console_control, FALSE);
    cli_cancel_event = NULL;
    CloseHandle(request.cancel_event);
    if (mat_win_utf8_to_wide(result->message, line, 2048)) {
        mat_win_console_write(GetStdHandle(code == MAT_EXIT_OK ? STD_OUTPUT_HANDLE : STD_ERROR_HANDLE), line);
        mat_win_console_write(GetStdHandle(code == MAT_EXIT_OK ? STD_OUTPUT_HANDLE : STD_ERROR_HANDLE), L"\r\n");
    }
    if (result->identity_reserved || (code == MAT_EXIT_OK && request.operation != MAT_OPERATION_PROBE)) {
        swprintf(line, 2048, L"ID=%06X\r\n", result->device_id);
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), line);
    }
    if (*result->job_directory) {
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), L"Job directory: ");
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), result->job_directory);
        mat_win_console_write(GetStdHandle(STD_OUTPUT_HANDLE), L"\r\n");
    }
    free(result); return code;
}

int wmain(int argc, wchar_t **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc == 1 || (argc == 2 && !wcscmp(argv[1], L"--gui"))) {
        /* Never hide the parent's console window. Detaching affects only us. */
        FreeConsole();
        return mat_win_gui(GetModuleHandleW(NULL));
    }
    return mat_win_cli(argc, argv);
}
