/* Initial BREAK window, continuous 256-byte budget; GPL-3.0.
 * Silicon evidence: hardware/power-entry. See provenance for exact code hashes. */
/* GPL-3.0. MAT Guard24 WDT-off m8/de, release 0.8.
 * Derived from Stefan Rueger urboot and the preserved MAT Guard24 sources.
 * WDT is enabled at 1 second in the loader and disabled on application handoff.
 * WDTON must be unprogrammed (1), where present. Interrupts remain disabled.
 * No urclock metadata. Full DE/LED code stays within 256 bytes.
 * The initial RX window is approximately 25 ms; runtime BREAK shares its loop.
 * See tools/prepare_wdt_templates.py and refs/wdt-off-provenance.json.
 */
#include <avr/io.h>
#ifndef SPMCR
#define SPMCR SPMCSR
#endif
#define IO(reg) _SFR_IO_ADDR(reg)
#ifndef MAT_DE_DDR
#define MAT_DE_DDR DDRD
#endif
#ifndef MAT_DE_PORT
#define MAT_DE_PORT PORTD
#endif
#ifndef MAT_DE_BIT
#define MAT_DE_BIT 2
#endif
#if MAT_LED_ENABLED && IO(MAT_DE_PORT) == IO(MAT_LED_PORT) && MAT_DE_BIT == MAT_LED_BIT
#error LED and DE must be independent GPIO
#endif
#define MAT_STACK_TOP 0x0086
#define MAT_BREAK_COUNTER 0x1886
#if F_CPU == 1000000UL
#define MAT_BREAK_DECREMENT 8
#else
#define MAT_BREAK_DECREMENT 4
#endif
#define MAT_DISCOVERY_MODE 1
#define MAT_DISCOVERY_CRC_XOR 0xf8
#define MAT_INFO_ADDRESS 0x8000
#define MAT_ID_BITS 24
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
#error PD0 RX and PD1 TX are reserved
#endif
#elif (IO(MAT_LED_PORT) == 0x18 && IO(MAT_LED_DDR) == 0x17) || (IO(MAT_LED_PORT) == 0x15 && IO(MAT_LED_DDR) == 0x14) || (IO(MAT_LED_PORT) == 0x1b && IO(MAT_LED_DDR) == 0x1a)
#if MAT_LED_BIT < 0 || MAT_LED_BIT > 7
#error GPIO bit must be 0..7; installation disables JTAG
#endif
#else
#error LED must use matching PORT/DDR on A, B, C or D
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
#if MAT_BREAK_COUNTER != 0x1886 || (MAT_BREAK_DECREMENT != 4 && MAT_BREAK_DECREMENT != 8)
#error Low-stack persistent-pair BREAK profile requires counter1886 and decrement4
#endif

#if !defined(MAT_WDTON_FUSE_PROGRAMMED) || MAT_WDTON_FUSE_PROGRAMMED != 0
#error Research requires unprogrammed WDTON (logic one)
#endif
#if !defined(MAT_DEVICE_ID) || MAT_DEVICE_ID < 1 || MAT_DEVICE_ID > 0xfffffeUL
#error Supply a unique 24-bit MAT_DEVICE_ID; 000000 and FFFFFF are reserved
#endif
#if !defined(MAT_DEVICE_CRC) || MAT_DEVICE_CRC < 0 || MAT_DEVICE_CRC > 255
#error Supply MAT_DEVICE_CRC over exactly three little-endian ID bytes
#endif
#if (!defined(__AVR_ATmega16__) && !defined(__AVR_ATmega16A__)) || (BAUD_RATE != 4800 && BAUD_RATE != 9600 && BAUD_RATE != 19200 && BAUD_RATE != 38400 && BAUD_RATE != 57600 && BAUD_RATE != 115200 && BAUD_RATE != 230400 && BAUD_RATE != 460800 && BAUD_RATE != 250000) || UART2X != 0 || AUTOBAUD != 0
#error ATmega16 with a supported normal UART divider required
#endif
#if START != 0x3f00 || RAMEND != 0x45f || SPM_PAGESIZE != 128 || FLASHEND != 16383
#error Fixed ATmega16 memory map and 256-byte boot section required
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


#ifndef F_CPU
#define F_CPU 7372800UL
#endif
#if (F_CPU != 1000000UL && F_CPU != 3686400UL && F_CPU != 4000000UL && F_CPU != 7372800UL && F_CPU != 8000000UL && F_CPU != 12000000UL && F_CPU != 16000000UL && F_CPU != 20000000UL)
#error Unsupported CPU clock
#endif
/* Nearest normal-speed divider; no U2X, at most 2% nominal baud error. */
#define MAT_UART_DIV ((F_CPU + 8UL * BAUD_RATE) / (16UL * BAUD_RATE))
#define MAT_UART_EXPECTED (16UL * BAUD_RATE * MAT_UART_DIV)
#if MAT_UART_DIV < 1 || MAT_UART_DIV > 256 || F_CPU * 100UL < MAT_UART_EXPECTED * 98UL || F_CPU * 100UL > MAT_UART_EXPECTED * 102UL
#error Normal UART divider exceeds 8 bits or 2 percent error
#endif
#if !defined(MAT_WDTON_FUSE_PROGRAMMED) || MAT_WDTON_FUSE_PROGRAMMED != 0
#error WDT-off handoff requires WDTON unprogrammed (1), where present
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
    ldi r18,0x86
    ldi r19,0x18
    in r2,IO(MCUCSR)
    ldi r30,lo8(RAMEND-1)
    ldi r31,hi8(RAMEND-1)
    /* ZH=04 clears the reset flags used here; a set BORF is retained. */
    out IO(MCUCSR),r31
    out IO(WDTCR),r19
    out IO(WDTCR),r18
    /* Read both mailbox bytes, then invalidate the high byte before stack use. */
    ld r26,Z+
    ld r27,Z
    st Z,r31
    /* Hardware-reset SPH=0 is retained. No CALL occurs before SPL=86;
     * the application owns its complete SP initialization on handoff. */
    sbrc r2,EXTRF
    rjmp boot_enable
    adiw r26,45
    sbrc r2,WDRF
    breq boot_enable
mailbox_done:
.global initial_wait_value
initial_wait_value:
#if ((F_CPU*25UL+1791999UL)/1792000UL) > 255
    ldi r27,255
#else
    ldi r27,((F_CPU*25UL+1791999UL)/1792000UL)
#endif
    /* All remaining reset causes share the same initial BREAK detector. */
/* After reset TXEN=0; in a parked boot session TXEN=1. Share this
 * discriminator with a HIGH sample instead of duplicating the exit tail. */

/* Shared initial/runtime detector. T starts clear and becomes set on RX.
 * Every HIGH restarts LOW qualification; X counts the initial window.
 * Z=1886, decrement4: at 7.3728 MHz LOW qualification takes about2.133 ms.
 * Initial timeout dispatches to the app; runtime timeout returns to PARK.
 * SPL=86, SPH=0 keeps all return addresses in SRAM. No CALL before entry.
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
    sbiw r26,1
    breq high_dispatch
    sbic IO(PIND),PD0
    rjmp park_high
    wdr
.global break_decrement
break_decrement:
    sbiw r30,MAT_BREAK_DECREMENT
    brcc park_low
boot_enable:
    /* No CALL precedes the first accepted entry. r18=86 gives a safe 0086
     * stack without another constant. A repeated entry may arrive with
     * abandoned frames; this executed OUT discards all of them. */
    out IO(SPL),r18
/* Configure UART only on actual boot entry, preserving reset UBRR on a
 * direct application handoff. UBRRH=0 and normal 8N1 are reset guarantees. */
uart_baud_value:
    ldi r24,(MAT_UART_DIV-1)
    out IO(UBRRL),r24
watchdog_setting:
    /* r19=18 is immutable and was initialized before the first reset scan. */
    out IO(WDTCR),r19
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
    out IO(EEARH),r17
    out IO(EEARL),r17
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
    cpse r25,r17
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
getaddrlength:
    /* First two bytes become r25:r24. MOVW copies them into Z without
     * changing Carry/Zero; the fallthrough getch receives byte three. */
    rcall getch
getselect_tail:
    rcall getch
    movw r30,r24
getch:
    in r16,IO(UCSRA)
    bst r16,RXC
    brtc getch
    wdr
    mov r24,r25
    in r25,IO(UDR)
    sbrs r16,FE
    ret
frame_error_abort:
high_dispatch:
rjmp_application:
    brtc mat_application_wrap
    rjmp park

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
command_dispatch:
    subi r25,2
bad_command:
    /* Essential mode barrier, including after a presence/CRC collision.
     * Never trade this word for LED space. */
    brcs frame_error_abort
    lsr r25
    brne generic_command
    rcall getaddrlength
    mov r28,r25
    brcs read_command
check_page_length:
    cpi r25,128
    brne bad_eop
    andi r30,0x80
    /* r28 already contains the strictly checked byte count (64). */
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
    /* r18 is always0x86. SPMIE(bit7) remains zero: every SPMCR write
     * is exactly01/03/05/11 and reset initializes it to zero. Erase/write hold PGERS/PGWRT until completion.
     * Fill/RWW-enable finish with the SPM instruction itself. This avoids
     * any assumption that RWWSRE clears on its own (not promised by the
     * ATmega16/L data sheet). AND preserves Carry/T and clears r1 on exit. */
    in r17,IO(SPMCR)
    andi r17,1
    brne spm_wait
ub_ret:
    ret

read_command:
    rcall get_sync
read_loop:
    lpm r25,Z+
    /* After Z++, bit6 remains clear for every physical FLASH byte. */
    sbrc r31,7
    in r25,IO(EEDR)
    rcall putch
    subi r28,1
    brne read_loop
    ret
.section .wrap,"a",@progbits
.global mat_application_wrap
mat_application_wrap:
