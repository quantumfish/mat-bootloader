/*
 * GUARD24 R2 ATmega16/L/A HOLDBREAK: Discovery01, ID24, hard guard + INFO + EEWE wait.
 * Full either-polarity selected LED: 250 code + 6 unused bytes = 256-byte boot section.
 * Separate ATmega16/L/A port. See generated GNU/model verification reports.
 * No hardware qualification is implied by this source file.
 *
 * Normal exact SELECT: ID24 little-endian, CRC8 over three bytes, command.
 * Normal FLASH READ03/WRITE02/SYNC30 formats and guards remain unchanged.
 * Discovery01-24: upper24, CRC8(upper)^F8, 00; lower24, CRC8(lower)^F8, 01.
 * Reply01 iff lower < ID <= upper, then PARK. The firmware does NOT check
 * threshold CRCs: canonical, XOR-F8 and arbitrary CRCs are all contained
 * when the two five-byte frames and their 00/01 mode bytes remain aligned.
 * Normal command00/01 are hard silent aborts, NOT generic SYNC aliases.
 * Host XOR-F8 separates threshold tokens from canonical SELECT tokens;
 * it adds no firmware bytes. This SHORT format is NOT compatible with the
 * previous 32-bit SELECT/discovery wire format; no mixed/auto-width support.
 * This does not promise containment after arbitrary mode corruption or
 * byte insertion/deletion. Normal SELECT and commands need a fresh session.
 *
 * EEPROM[000] is read into EEDR at accepted boot entry and kept as snapshot.
 * Defined INFO query: exact-select, then READ03 00 80 01 20 returns
 * 20 EEPROM[000] 2E. Physical FLASH0000..3FFF reads are unchanged.
 * READ8000 is a custom INFO address, not physical Flash or full EEPROM API.
 * Accepted entry waits for BOTH EEWE=0 and released BREAK before the first
 * SPMCR write or EEPROM address/read access. No application EEWE=0 promise.
 * EEAR reset is undefined; both bytes are explicitly initialized.
 * R2 refreshes WDT while BREAK is held OR EEPROM remains busy. This wait
 * has no firmware timeout: it permits manual BREAK release, but cannot
 * recover a hypothetical permanently stuck EEWE peripheral by watchdog.
 * After release/readiness, normal command watchdog timeouts are unchanged.
 *
 * Selected LED: compile-time PORT, DDR, bit and active level (0 or 1).
 * ON sets the active PORT level, then enables DDR; PARK drives inactive.
 * Before the first ON, reset DDR=0 remains high-Z. Direct resistor+LED to
 * either rail is OFF; an external driver must provide its normal reset bias.
 * After first ON, the dedicated LED pin remains an output until app/reset.
 * ON follows a successful exact-selected normal command; host must send
 * SYNC and get human confirmation BEFORE any WRITE. OFF on PARK/BREAK.
 * Host supplies visible blink timing; no timer, delay or autonomous blink.
 *
 * Fixed ATmega16/L/A, F_CPU7372800, fixed baud8N1. PD0RX, PD1TX, PD2DE=/RE.
 * Hardware-reset entry. No WDTON fuse exists on ATmega16/L/A.
 * Accepted boot entry enables the watchdog in software; application handoff
 * must service/reconfigure it. A power-on direct app handoff leaves WDT off. r18=8E and r19=18 are immutable.
 * WDTCR7 is documented RO/read-zero on ATmega16/L/A; effective watchdog setting0E.
 * This deliberately is NOT portability beyond ATmega16/L/A for reserved bits.
 * SPH remains reset0, stack008E, min0088, bytes0089..008E; application
 * initializes its own SP/GPIO/peripherals and gets no reset-state promise.
 * Mailbox045E=D3/045F=FF; high byte overwritten with04 before any CALL.
 * MCUCSR write04 clears PORF/EXTRF/WDRF, preserves existing BORF (unused).
 * Counter188E/decrement2:3143 iterations,22000cycles=2.983941ms LOW.
 * R2 checks this LOW condition after every reset not already accepted by
 * EXTRF or the WDRF/mailbox path (including non-mailbox WDT and BOR resets).
 * RX HIGH still hands directly to the application; there is no new grace
 * window after reset. BREAK must already be LOW at that initial sample.
 * Two-word exchange versus frozen r1: remove PORF gate; add wait-loop WDR.
 * Runtime PARK keepalive and the full LOW qualification are unchanged.
 * Software RX gating, FE-before-UDR, strict128-byte WRITE, EOP, Flash guard,
 * page-buffer cleanup and TXC/DE sequencing are retained; IDs shorten to24.
 * r1 becomes zero in the first RWW helper, before all active control
 * boundaries. Direct application handoff leaves r1 unspecified (bare MCU).
 * RWWSRE ignores Z and R1:R0; no pre-RWW instruction reads r1.
 * Rolling RX is r25:r24. Three-instruction prefix preserves ID Carry/Zero.
 * GPL-3.0, derived from Stefan Rueger urboot and preserved MAT SW248.
 */
#include <avr/io.h>
#define IO(reg) _SFR_IO_ADDR(reg)
#define MAT_STACK_TOP 0x008e
#define MAT_BREAK_COUNTER 0x188e
#define MAT_BREAK_DECREMENT 2
#define MAT_DISCOVERY_MODE 1
#define MAT_DISCOVERY_CRC_XOR 0xf8
#define MAT_INFO_ADDRESS 0x8000
#define MAT_ID_BITS 24
#define MAT_APPLICATION_WRAP 0x4000
/* The template defaults to PD2. The host customizer patches only these three
 * DE operands; standalone builds may supply the same GPIO explicitly. */
#ifndef MAT_DE_PORT
#define MAT_DE_PORT PORTD
#endif
#ifndef MAT_DE_DDR
#define MAT_DE_DDR DDRD
#endif
#ifndef MAT_DE_BIT
#define MAT_DE_BIT 2
#endif
#if (IO(MAT_DE_PORT) == 0x12 && IO(MAT_DE_DDR) == 0x11)
#if MAT_DE_BIT < 2 || MAT_DE_BIT > 7
#error DE cannot use UART PD0/PD1
#endif
#elif (IO(MAT_DE_PORT) == 0x18 && IO(MAT_DE_DDR) == 0x17) || (IO(MAT_DE_PORT) == 0x15 && IO(MAT_DE_DDR) == 0x14) || (IO(MAT_DE_PORT) == 0x1b && IO(MAT_DE_DDR) == 0x1a)
#if MAT_DE_BIT < 0 || MAT_DE_BIT > 7
#error DE GPIO bit must be 0..7
#endif
#else
#error DE must use matching PORT/DDR on A, B, C or D
#endif
#ifndef MAT_LED_ENABLED
#define MAT_LED_ENABLED 1
#endif
#if MAT_LED_ENABLED != 0 && MAT_LED_ENABLED != 1
#error MAT_LED_ENABLED must be 0 or 1
#endif
#ifndef MAT_LED_PORT
#define MAT_LED_PORT PORTD
#endif
#ifndef MAT_LED_DDR
#define MAT_LED_DDR DDRD
#endif
#ifndef MAT_LED_BIT
#define MAT_LED_BIT 3
#endif
#ifndef MAT_LED_ACTIVE_HIGH
#define MAT_LED_ACTIVE_HIGH 1
#endif
#if MAT_LED_ACTIVE_HIGH != 0 && MAT_LED_ACTIVE_HIGH != 1
#error MAT_LED_ACTIVE_HIGH must be 0 or 1
#endif
#if (IO(MAT_LED_PORT) == 0x12 && IO(MAT_LED_DDR) == 0x11)
#if MAT_LED_BIT < 2 || MAT_LED_BIT > 7
#error PD0 RX and PD1 TX are reserved; LED and selected DE must differ
#endif
#elif (IO(MAT_LED_PORT) == 0x18 && IO(MAT_LED_DDR) == 0x17) || (IO(MAT_LED_PORT) == 0x15 && IO(MAT_LED_DDR) == 0x14) || (IO(MAT_LED_PORT) == 0x1b && IO(MAT_LED_DDR) == 0x1a)
#if MAT_LED_BIT < 0 || MAT_LED_BIT > 7
#error GPIO bit must be 0..7; JTAG must be disabled by the installation fuses
#endif
#else
#error LED must use matching PORT/DDR on A, B, C or D
#endif
#if MAT_LED_ENABLED && IO(MAT_LED_PORT) == IO(MAT_DE_PORT) && MAT_LED_BIT == MAT_DE_BIT
#error LED and DE require independent GPIOs
#endif
#ifndef MAT_SOFTWARE_RX_GATING
#define MAT_SOFTWARE_RX_GATING 1
#endif
#if MAT_SOFTWARE_RX_GATING != 0 && MAT_SOFTWARE_RX_GATING != 1
#error MAT_SOFTWARE_RX_GATING must be 0 or 1
#endif
#if !MAT_SOFTWARE_RX_GATING && (!defined(MAT_DE_RE_TIED) || MAT_DE_RE_TIED != 1)
#error Hardware-only receive gating requires explicitly acknowledged tied DE and /RE
#endif
#if MAT_BREAK_COUNTER != 0x188e || MAT_BREAK_DECREMENT != 2
#error Low-stack persistent-pair BREAK profile requires counter188E and decrement2
#endif

#if !defined(MAT_SOFTWARE_WATCHDOG_REQUIRED) || MAT_SOFTWARE_WATCHDOG_REQUIRED != 1
#error Explicitly acknowledge the software-watchdog application handoff contract
#endif
#if !defined(MAT_DEVICE_ID) || MAT_DEVICE_ID < 1 || MAT_DEVICE_ID > 0xfffffeUL
#error Supply a unique 24-bit MAT_DEVICE_ID; 000000 and FFFFFF are reserved
#endif
#if !defined(MAT_DEVICE_CRC) || MAT_DEVICE_CRC < 0 || MAT_DEVICE_CRC > 255
#error Supply MAT_DEVICE_CRC over exactly three little-endian ID bytes
#endif
#if (!defined(__AVR_ATmega16__) && !defined(__AVR_ATmega16A__)) || F_CPU != 7372800UL || (BAUD_RATE != 9600 && BAUD_RATE != 19200 && BAUD_RATE != 38400 && BAUD_RATE != 57600 && BAUD_RATE != 115200 && BAUD_RATE != 230400 && BAUD_RATE != 460800) || UART2X != 0 || AUTOBAUD != 0
#error Fixed ATmega16/L/A / 7.3728 MHz / normal UART and one of seven supported baud rates required
#endif
#if MAT_APPLICATION_WRAP != FLASHEND+1
#error Application handoff must wrap at the end of physical Flash
#endif
#if START != 0x3f00 || RAMEND != 0x45f || SPM_PAGESIZE != 128 || FLASHEND != 16383
#error Fixed ATmega16/L/A memory map and 256-byte boot section required
#endif
#if EEPROM || DUAL || VBL || FRILLS || PGMWRITEPAGE || BLINK || CHIP_ERASE || TEMPLATE || UARTNUM || AUTOBAUD_TRAIN
#error Minimal fixed urprotocol features required
#endif
#if !MAILBOX_ENTRY || !MAT_STRICT_PAGE_LENGTH
#error Mailbox and strict page length are mandatory
#endif
#define MAT_WDTO_1S 1
#define MAT_WDTO_SELECT_(x) MAT_WDTO_##x
#define MAT_WDTO_SELECT(x) MAT_WDTO_SELECT_(x)
#if MAT_WDTO_SELECT(WDTO) != 1
#error One-second upload watchdog required
#endif
#if IO(PIND) != 0x10 || IO(PORTD) != 0x12 || IO(UCSRA) != 0x0b || IO(UCSRB) != 0x0a || IO(SPMCR) != 0x37 || IO(WDTCR) != 0x21
#error Unsupported I/O map
#endif

.section .init9,"ax",@progbits
.global main, command_loop, getaddrlength, getch, get_sync, putch
.global writebufferX, ub_spm, ub_ret, rww_enable, watchdog_setting
.global tx_wait, rjmp_application, bad_command, bad_eop, check_page_length
.global break_low, break_wait_release, mailbox_done, boot_enable
.global park, park_high, park_low, select_start, select_id0, select_id1, select_id2, select_crc, getselect_tail
.global uart_baud_value, frame_error_abort, high_dispatch
.global led_selected_on, led_ddr_enable, led_selected_off, eeprom_snapshot, mode_dispatch
.type main,@function
main:
    sbi IO(PORTD),PD0
    /* Only DE=/RE is an ordinary GPIO output. TXEN overrides DDD1. */
    sbi IO(MAT_DE_DDR),MAT_DE_BIT
    ldi r18,0x8e
    ldi r19,0x18
    in r2,IO(MCUCSR)
    ldi r30,lo8(RAMEND-1)
    ldi r31,hi8(RAMEND-1)
    /* ZH=04 clears the reset flags used here; a set BORF is retained. */
    out IO(MCUCSR),r31
    /* Read both mailbox bytes, then invalidate the high byte before stack use. */
    ld r26,Z+
    ld r27,Z
    st Z,r31
    /* Hardware-reset SPH=0 is retained. No CALL occurs before SPL=8E;
     * the application owns its complete SP initialization on handoff. */
    sbrc r2,EXTRF
    rjmp boot_enable
    adiw r26,45
    sbrc r2,WDRF
    breq boot_enable
mailbox_done:
    /* All remaining reset causes share the same initial BREAK detector. */
    rjmp park_high
/* After reset TXEN=0; in a parked boot session TXEN=1. Share this
 * discriminator with a HIGH sample instead of duplicating the exit tail. */
high_dispatch:
    sbis IO(UCSRB),TXEN
rjmp_application:
    rjmp mat_application_wrap

/* Shared reset/runtime detector. TXEN is zero until the first accepted entry;
 * on HIGH, high_dispatch goes to the app after reset or restarts this counter
 * for a parked boot session. RX stays off throughout qualification.
 * Z=0x188E (6286), decrement2: 3143*7-1 = 22000 cycles,
 * nominal 2.983941 ms. LOW sampling gap is 7 cycles, runtime HIGH path
 * is 10 cycles including the LED OFF hook; both remain below the 16-cycle
 * stop bit at 460800. Every observed HIGH restarts the complete LOW count.
 * No CALL here. SPH stays0: three nested calls from008E reach0088,
 * and return-address bytes0089..008E are genuine SRAM above0060.
 * Boot entry resets SPL=8E and discards all interrupted call frames.
 * r18=8E is a dedicated fixed-ATmega16 WDT/SPM/stack constant.
 */
park:
led_selected_off:
#if MAT_LED_ENABLED
#if MAT_LED_ACTIVE_HIGH
    cbi IO(MAT_LED_PORT),MAT_LED_BIT
#else
    sbi IO(MAT_LED_PORT),MAT_LED_BIT
#endif
#endif
    cbi IO(UCSRB),RXEN
park_high:
    movw r30,r18
break_low:
park_low:
    sbic IO(PIND),PD0
    rjmp high_dispatch
    wdr
    sbiw r30,MAT_BREAK_DECREMENT
    brne park_low
boot_enable:
    /* No CALL precedes the first accepted entry. r18=8E gives a safe 008E
     * stack without another constant. A repeated entry may arrive with
     * abandoned frames; this executed OUT discards all of them. */
    out IO(SPL),r18
/* Configure UART only on actual boot entry, preserving reset UBRR on a
 * direct application handoff. UBRRH=0 and normal 8N1 are reset guarantees. */
uart_baud_value:
    ldi r24,(7372800/(16*BAUD_RATE)-1)
    out IO(UBRRL),r24
watchdog_setting:
    /* r19=18 is immutable and was initialized before the first reset scan. */
    out IO(WDTCR),r19
    out IO(WDTCR),r18
break_wait_release:
    /* Human-held BREAK must not consume the command watchdog window.
     * A busy EEPROM write may survive reset: exit only when it is done
     * AND RX is high. WDR also makes an EEWE-stuck wait unbounded.
     * Keep the independent park_low WDR; do not move it into this loop. */
    wdr
    sbis IO(EECR),EEWE
    sbis IO(PIND),PD0
    rjmp break_wait_release
    out IO(UCSRB),r19
    /* Clear stale temporary page words after an aborted prior WRITE. */
    rcall rww_enable
eeprom_snapshot:
    out IO(EEARH),r1
    out IO(EEARL),r1
    sbi IO(EECR),EERE
select_start:
    /* Reuse the three-byte receiver and carry chained C/Z through getch.
     * The three ID bytes establish unsigned Carry; CRC is checked only
     * after Discovery mode classification, on the normal SELECT path. */
    rcall getaddrlength
select_id0:
    subi r30,(MAT_DEVICE_ID & 255)
select_id1:
    sbci r31,((MAT_DEVICE_ID >> 8) & 255)
select_id2:
    sbci r25,((MAT_DEVICE_ID >> 16) & 255)
    /* Reuse the two-byte suffix: receive CRC, MOVW gives ZH=CRC, then
     * receive mode/command. ZL is discarded ID2 subtraction residue.
     * The suffix preserves full 24-bit ID Carry/Zero without a new word. */
    rcall getselect_tail
mode_dispatch:
    /* CPSE and both BRCC preserve C/Z. Zero mode skips only the first
     * BRCC; nonzero upper/equality modes reach the existing CRC check. */
    cpse r25,r1
    brcc select_crc
    brcc select_start
range_lower:
    cpi r25,MAT_DISCOVERY_MODE
    brne park
    rcall putch
selected_first_command:
select_crc:
    sbci r31,MAT_DEVICE_CRC
    brne park
dispatch_first_command:
    rcall command_dispatch
send_ok:
led_selected_on:
#if MAT_LED_ENABLED
#if MAT_LED_ACTIVE_HIGH
    sbi IO(MAT_LED_PORT),MAT_LED_BIT
#else
    cbi IO(MAT_LED_PORT),MAT_LED_BIT
#endif
led_ddr_enable:
    sbi IO(MAT_LED_DDR),MAT_LED_BIT
#endif
    ldi r25,0x2e
    rcall putch
command_loop:
    rcall getch
    rjmp dispatch_first_command
command_dispatch:
    subi r25,2
bad_command:
    /* Essential mode barrier, including after a presence/CRC collision.
     * Never trade this word for LED space. */
    brcs park
    lsr r25
    brne generic_command
    rcall getaddrlength
    mov r28,r25
    brcs read_command
check_page_length:
    cpi r25,128
    brne bad_eop
    andi r30,0x80
    /* r28 already contains the strictly checked byte count (128). */
receive_page:
fill_page:
    /* Consecutive getch calls produce r25:r24 = high:low. Keep r1 zero
     * during both receives, then copy the complete word into r1:r0. */
    rcall getch
    rcall getch
    movw r0,r24
    ldi r24,1
    rcall ub_spm
    subi r30,-2
    subi r28,2
    brne receive_page
    subi r30,128
    rcall get_sync
writebufferX:
    cpi r31,(START >> 8)
    brcc rww_enable
    ldi r24,3
    rcall ub_spm
    ldi r24,5
    rcall ub_spm
rww_enable:
    ldi r24,17
ub_spm:
    out IO(SPMCR),r24
    spm
spm_wait:
    /* r18 is always0x8E. SPMIE(bit7) remains zero: every SPMCR write
     * is exactly01/03/05/11 and reset initializes it to zero. Erase/write hold PGERS/PGWRT until completion.
     * Fill/RWW-enable finish with the SPM instruction itself. This avoids
     * any assumption that RWWSRE clears on its own (not promised by the
     * ATmega8/L data sheet). AND preserves Carry/T and clears r1 on exit. */
    in r1,IO(SPMCR)
    and r1,r18
    brne spm_wait
ub_ret:
    ret

read_command:
    rcall get_sync
read_loop:
    lpm r25,Z+
    /* After Z++, bit7 remains clear even for the final physical byte3FFF.
     * READ8000 is the EEPROM[0] snapshot. Physical Flash is0000..3FFF. */
    sbrc r31,7
    in r25,IO(EEDR)
    rcall putch
    subi r28,1
    brne read_loop
    ret
generic_command:
get_sync:
    rcall getch
    cpi r25,0x20
bad_eop:
    /* Reuse getch's existing RJMP as a near abort trampoline. */
    brne frame_error_abort
putch:
#if MAT_SOFTWARE_RX_GATING
    /* Preserve v3's receive/FIFO flush semantics, beyond hardware anti-echo. */
    cbi IO(UCSRB),RXEN
#endif
    sbi IO(MAT_DE_PORT),MAT_DE_BIT
    sbi IO(UCSRA),TXC
    out IO(UDR),r25
tx_wait:
    sbis IO(UCSRA),TXC
    rjmp tx_wait
    cbi IO(MAT_DE_PORT),MAT_DE_BIT
#if MAT_SOFTWARE_RX_GATING
    sbi IO(UCSRB),RXEN
#endif
    ret
getaddrlength:
    /* First two bytes become r25:r24. MOVW copies them into Z without
     * changing Carry/Zero; the fallthrough getch receives byte three. */
    rcall getch
getselect_tail:
    rcall getch
    movw r30,r24
getch:
    sbis IO(UCSRA),RXC
    rjmp getch
    /* Status BEFORE UDR. SBIC/RJMP preserve all SREG flags on normal RX;
     * dispatch depends on Carry. FE aborts into PARK; FE alone never SELECTs. */
    sbic IO(UCSRA),FE
frame_error_abort:
    rjmp park
    wdr
    /* MOV is after the FE gate and preserves all SREG bits. */
    mov r24,r25
    in r25,IO(UDR)
    ret


/* No urclock metadata is advertised: MAT SELECT/discovery is a different
 * protocol. This linker-placed padding keeps the installed section256bytes. */
.section .boot_padding,"a",@progbits
    .fill 6,1,0xff
    .global mat_application_wrap
mat_application_wrap:
