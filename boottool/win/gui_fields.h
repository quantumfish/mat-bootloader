/* Internal Win32 form description. JSON metadata stays in mat_config. */
typedef enum { FIELD_TEXT, FIELD_UINT, FIELD_BOOL, FIELD_PIN,
               FIELD_CHOICE_TEXT, FIELD_CHOICE_UINT } field_kind;
typedef struct { const wchar_t *label; const char *text; unsigned value; } gui_choice;
typedef struct {
    const wchar_t *label;
    field_kind kind;
    size_t offset, capacity;
    int readonly, column, row, inline_position;
    const gui_choice *choices;
    size_t choice_count;
} field_spec;
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
static const gui_choice mcu_choices[] = {
    {L"ATmega8L (2.7–5.5 V)", "atmega8l", 0}, {L"ATmega8 (4.5–5.5 V)", "atmega8", 0},
    {L"ATmega16 (4.5–5.5 V)", "atmega16", 0},
    {L"ATmega16L (2.7–5.5 V)", "atmega16l", 0}, {L"ATmega16A (2.7–5.5 V)", "atmega16a", 0},
    {L"ATmega88", "atmega88", 0}, {L"ATmega88P", "atmega88p", 0},
    {L"ATmega168", "atmega168", 0}, {L"ATmega168P", "atmega168p", 0},
    {L"ATmega328", "atmega328", 0}, {L"ATmega328P", "atmega328p", 0},
    {L"ATmega328PB", "atmega328pb", 0}};
static const gui_choice clock_choices[] = {
    {L"Crystal", "external_crystal", 0}, {L"External clock", "external_clock", 0},
    {L"Internal RC", "internal_rc", 0}};
static const gui_choice frequency_choices[] = {
    {L"1 MHz",NULL,1000000u},
    {L"3.6864 MHz",NULL,3686400u}, {L"4 MHz",NULL,4000000u},
    {L"7.3728 MHz",NULL,7372800u}, {L"8 MHz",NULL,8000000u},
    {L"12 MHz",NULL,12000000u}, {L"16 MHz",NULL,16000000u}};
static const gui_choice divider_choices[] = {
    {L"1 (source = CPU)",NULL,1u}, {L"8 (8 MHz -> 1 MHz)",NULL,8u}};
static const gui_choice supply_choices[] = {
    {L"1.8 V",NULL,1800u}, {L"2.7 V",NULL,2700u},
    {L"3.3 V",NULL,3300u}, {L"5 V",NULL,5000u}};
static const gui_choice startup_choices[] = {
    {L"16K clocks + 65 ms", "16k_65ms", 0}, {L"6 clocks + 65 ms", "6ck_65ms", 0}};
static const gui_choice bod_choices[] = {
    {L"Off", NULL, 0}, {L"2.7 V", NULL, 2700}, {L"4.0 V", NULL, 4000},
    {L"4.3 V", NULL, 4300}};
static const gui_choice baud_choices[] = {
    {L"4800",NULL,4800}, {L"9600",NULL,9600}, {L"19200",NULL,19200},
    {L"38400",NULL,38400}, {L"57600",NULL,57600}, {L"115200",NULL,115200},
    {L"230400",NULL,230400}, {L"250000",NULL,250000}, {L"460800",NULL,460800}};
static const gui_choice level_choices[] = {{L"Low (0)",NULL,0}, {L"High (1)",NULL,1}};
static const gui_choice de_choices[] = {{L"DE/RE enabled",NULL,1}, {L"DE/RE not used",NULL,0}};
#define TF(label,member,ro,c,r) {label,FIELD_TEXT,offsetof(mat_config,member),sizeof(((mat_config*)0)->member),ro,c,r,0,NULL,0}
#define UF(label,member,c,r) {label,FIELD_UINT,offsetof(mat_config,member),0,0,c,r,0,NULL,0}
#define BF(label,member,c,r) {label,FIELD_BOOL,offsetof(mat_config,member),0,0,c,r,0,NULL,0}
#define PF(label,member,c,r) {label,FIELD_PIN,offsetof(mat_config,member),0,0,c,r,0,NULL,0}
#define CT(label,member,c,r,opts) {label,FIELD_CHOICE_TEXT,offsetof(mat_config,member),sizeof(((mat_config*)0)->member),0,c,r,0,opts,COUNT(opts)}
#define CU(label,member,c,r,opts) {label,FIELD_CHOICE_UINT,offsetof(mat_config,member),0,0,c,r,0,opts,COUNT(opts)}
static const field_spec fields[] = {
    CT(L"MCU", mcu, 0, 0, mcu_choices),
    TF(L"Bootloader version (fixed)", bootloader_version, 1, 0, 1),
    CT(L"Clock source", clock_type, 0, 2, clock_choices),
    CU(L"CPU clock", cpu_hz, 0, 3, frequency_choices),
    CU(L"Clock divider", clock_divider, 0, 4, divider_choices),
    CT(L"Clock startup preset", clock_startup, 0, 5, startup_choices),
    BF(L"Crystal full swing", crystal_full_swing, 0, 6),
    CU(L"Power supply", supply_mv, 0, 7, supply_choices),
    CU(L"Brown-out", bod_mv, 0, 8, bod_choices),
    BF(L"EESAVE for future erases", eesave, 0, 9),
    CU(L"UART baud", rs485_baud, 1, 0, baud_choices),
    {L"DE / RE mode",FIELD_CHOICE_UINT,offsetof(mat_config,de_enabled),0,0,1,1,2,de_choices,COUNT(de_choices)},
    PF(L"DE / RE pin", de, 1, 1),
    BF(L"LED fitted", led_enabled, 1, 2),
    PF(L"LED pin", led, 1, 3),
    {L"Active level",FIELD_CHOICE_UINT,offsetof(mat_config,led_active_level),0,0,1,3,1,level_choices,COUNT(level_choices)},
    UF(L"Bus address, EEPROM[0]", bus_address, 1, 4)
};
#define FIELD_COUNT COUNT(fields)
typedef struct {
    HWND window, labels[FIELD_COUNT], edits[FIELD_COUNT], log, status, path_label;
    HWND buttons[4], probe_button, fuse_summary;
    HWND progress_bar, boot_tip, programmer_summary, programmed_id, settings_status;
    int settings_valid;
    unsigned char field_invalid[FIELD_COUNT];
    HFONT font;
    HANDLE worker, cancel_event;
    mat_config config;
    mat_win_request request;
    wchar_t path[MAT_PATH_CAP];
    unsigned log_characters;
    int updating, discovering, search_manual, search_all, rescan_pending, search_stopping;
    int shared_consent;
    unsigned progress_percent;
    mat_config accepted_pins;
    wchar_t boot_tip_text[160];
    char search_mcu[24];
    int programmer_ready;
    mat_programmer_device detected_programmer;
    char detected_mcu[24];
} gui_state;
#undef TF
#undef UF
#undef BF
#undef PF
#undef CT
#undef CU
