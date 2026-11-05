/*
 * EXPERIMENT: rolling two-byte RX window, independent SW248 ultra audit.
 * Frozen SW250 is preserved. Current RX/TX byte is r25; getch copies its
 * pre-RX value to r24 before reading the next byte into r25.
 * RX adds one word; MOVW saves one each in getaddrlength and WRITE:
 * net one word (two bytes) smaller than frozen SW250.
 * Canonical v4 is preserved. This source is not promoted by size alone.
 * MAT urboot ID32 Discovery, ATmega8/L only, GPL-3.0.
 * Derived from Stefan Rueger urboot u8.0 and MAT compact boot (2026-11-02).
 *
 * Hardware-reset entry only; programmed WDTON is mandatory.
 * Fixed 7.3728 MHz, fixed baud, 8N1. RXD=PD0, TXD=PD1, DE=/RE=PD2.
 * Only DE direction and the PD0 pull-up are initialized as ordinary GPIO.
 * All application startup, pin policy and peripheral initialization belong
 * to the application. Boot does not restore a reset-equivalent machine.
 *
 * SELECT: ID0, ID1, ID2, ID3, CRC8. CRC poly07/init00/nonreflected/xorout00.
 * Exact normal selection checks all five bytes; existing READ/WRITE/SYNC
 * wire formats and strict WRITE length/EOP/address checks are retained.
 * Discovery: upper[4],CRC,00 then lower[4],CRC,01 after every BREAK.
 * Presence01 is emitted iff lower < ID <= upper, then PARK. Threshold CRC
 * is deliberately unchecked; normal SELECT CRC is checked. No mute state.
 *
 * Mailbox 045E=D3,045F=FF is read and high-byte-cleared before first CALL.
 * Boot stack is 040E, established at every boot_enable before any CALL.
 * BREAK qualifier085F has 15000 LOW-loop cycles.
 * Temporary SPM words may be filled before EOP, but persistent Flash erase/
 * write happens only after correct EOP and application-range validation.
 * Reentry/protected-write clear the temporary buffer.
 *
 * r2 carries reset flags for compatibility, without promising app ABI.
 * r1 is zero at RX/control/TX boundaries; briefly holds the high payload
 * byte while preparing SPM. The SPM helper restores it to zero.
 * Internal helpers are NOT application-callable APIs.
 *
 * Default software RX gating keeps v3 FIFO/ongoing-frame flush semantics.
 * The optional smaller hardware-only variant requires tied DE=/RE and
 * qualified stop-and-wait traffic; it does NOT have identical FIFO behavior.
 */
#include <avr/io.h>
#define IO(reg) _SFR_IO_ADDR(reg)
#define MAT_STACK_TOP 0x040e
#define MAT_BREAK_RELOAD_LOW 0x5f
#define MAT_BREAK_COUNTER 0x085f
#ifndef MAT_SOFTWARE_RX_GATING
#define MAT_SOFTWARE_RX_GATING 1
#endif
#if MAT_SOFTWARE_RX_GATING != 0 && MAT_SOFTWARE_RX_GATING != 1
#error MAT_SOFTWARE_RX_GATING must be 0 or 1
#endif
#if !MAT_SOFTWARE_RX_GATING && (!defined(MAT_DE_RE_TIED) || MAT_DE_RE_TIED != 1)
#error Hardware-only receive gating requires explicitly acknowledged tied DE and /RE
#endif
#if (MAT_BREAK_COUNTER & 255) != MAT_BREAK_RELOAD_LOW
#error Counter low byte must equal break reload low byte
#endif

#if !defined(MAT_WDTON_FUSE_PROGRAMMED) || MAT_WDTON_FUSE_PROGRAMMED != 1
#error Explicitly acknowledge programmed WDTON (logic zero)
#endif
#if !defined(MAT_DEVICE_ID) || MAT_DEVICE_ID < 1 || MAT_DEVICE_ID > 0xfffffffeUL
#error Supply a unique 32-bit MAT_DEVICE_ID; 00000000 and FFFFFFFF are reserved
#endif
#if !defined(MAT_DEVICE_CRC) || MAT_DEVICE_CRC < 0 || MAT_DEVICE_CRC > 255
#error Supply MAT_DEVICE_CRC computed by build_bus_id32.py
#endif
#if !defined(__AVR_ATmega8__) || F_CPU != 7372800UL || (BAUD_RATE != 9600 && BAUD_RATE != 19200 && BAUD_RATE != 38400 && BAUD_RATE != 57600 && BAUD_RATE != 115200 && BAUD_RATE != 230400 && BAUD_RATE != 460800) || UART2X != 0 || AUTOBAUD != 0
#error Fixed ATmega8 / 7.3728 MHz / normal UART and one of seven supported baud rates required
#endif
#if START != 0x1f00 || RAMEND != 0x45f || SPM_PAGESIZE != 64 || FLASHEND != 8191
#error Fixed ATmega8 memory map and 256-byte boot section required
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
.global park, park_high, park_low, select_start, select_id0, select_id1, select_id2, select_id3, select_crc
.global uart_baud_value, frame_error_abort, high_dispatch
.type main,@function
main:
    eor r1,r1
    sbi IO(PORTD),PD0
    /* Only DE=/RE is an ordinary GPIO output. TXEN overrides DDD1. */
    sbi IO(DDRD),PD2
    ldi r18,0x0e
    in r2,IO(MCUCSR)
    out IO(MCUCSR),r1
    ldi r30,lo8(RAMEND-1)
    ldi r31,hi8(RAMEND-1)
    /* Read both mailbox bytes, then invalidate the high byte before stack use. */
    ld r26,Z+
    ld r27,Z
    st Z,r1
    /* Z now equals RAMEND. Set SPH=4 before any CALL; defer SPL until
     * accepted boot entry. Application owns its complete SP initialization. */
    out IO(SPH),r31
    sbrc r2,EXTRF
    rjmp boot_enable
    adiw r26,45
    sbrc r2,WDRF
    breq boot_enable
mailbox_done:
    sbrc r2,PORF
    rjmp park_high
/* After reset TXEN=0; in a parked boot session TXEN=1. Share this
 * discriminator with a HIGH sample instead of duplicating the exit tail. */
high_dispatch:
    sbis IO(UCSRB),TXEN
rjmp_application:
    rjmp urboot_version+6

/* Shared POR/runtime detector. TXEN is zero until the first accepted entry;
 * on HIGH, high_dispatch goes to the app for POR or restarts this counter
 * for a parked boot session. RX stays off throughout qualification.
 * Z=0x085F (2143): 2143*7-1 = 15000 cycles, nominal 2.034505 ms.
 * LOW sampling gap is 7 cycles, runtime HIGH path is 9, both < the 16-cycle
 * stop bit at 460800. Every observed HIGH restarts the complete LOW count.
 * No CALL here. SPH stays 4: even three nested calls from 040E stay above
 * 0400. Boot entry resets SPL=0E and discards all interrupted call frames.
 * r18=0x0E is a dedicated WDT/SPM constant, never a board-port requirement.
 */
park:
    cbi IO(UCSRB),RXEN
park_high:
    ldi r30,MAT_BREAK_RELOAD_LOW
    ldi r31,hi8(MAT_BREAK_COUNTER)
break_low:
park_low:
    sbic IO(PIND),PD0
    rjmp high_dispatch
    wdr
    sbiw r30,1
    brne park_low
boot_enable:
    /* No CALL precedes the first accepted entry. r18=0E gives a safe 040E
     * stack without another constant. A repeated entry may arrive with
     * abandoned frames; this executed OUT discards all of them. */
    out IO(SPL),r18
/* Configure UART only on actual boot entry, preserving reset UBRR on a
 * direct application handoff. UBRRH=0 and normal 8N1 are reset guarantees. */
uart_baud_value:
    ldi r24,(7372800/(16*BAUD_RATE)-1)
    out IO(UBRRL),r24
watchdog_setting:
    /* r25 is also the RX/TX byte register; restore 18 at EVERY boot entry. */
    ldi r25,0x18
    out IO(WDTCR),r25
    out IO(WDTCR),r18
break_wait_release:
    sbis IO(PIND),PD0
    rjmp break_wait_release
    out IO(UCSRB),r25
    /* Clear stale temporary page words after an aborted prior WRITE. */
    rcall rww_enable
select_start:
    /* Reuse the three-byte receiver and carry chained C/Z through getch.
     * The four ID bytes establish unsigned Carry; CRC is checked only
     * after Discovery mode classification, on the normal SELECT path. */
    rcall getaddrlength
select_id0:
    subi r30,(MAT_DEVICE_ID & 255)
select_id1:
    sbci r31,((MAT_DEVICE_ID >> 8) & 255)
select_id2:
    sbci r25,((MAT_DEVICE_ID >> 16) & 255)
    /* Receive ID3, CRC and first mode/command in one existing helper call. */
    rcall getaddrlength
select_id3:
    sbci r30,((MAT_DEVICE_ID >> 24) & 255)
mode_dispatch:
    /* C-first variant: no dependency on a global r27 constant.
     * C=0: mode00 keeps upper-bound candidates; other modes require Z=1.
     * C=1: only mode01 emits presence. CPI makes Z=1, so the shared normal
     * gate reaches command_dispatch with 01, where SUBI2/BRCS rejects it
     * immediately. No getch, WRITE, READ or command wait is reached.
     */
    brcs range_lower
    cpse r25,r1
    rjmp selected_first_command
    rjmp select_start
range_lower:
    cpi r25,1
    brne park
    rcall putch
selected_first_command:
select_crc:
    sbci r31,MAT_DEVICE_CRC
    brne park
dispatch_first_command:
    rcall command_dispatch
send_ok:
    ldi r25,0x2e
    rcall putch
command_loop:
    rcall getch
    rjmp dispatch_first_command
command_dispatch:
    subi r25,2
bad_command:
    brcs park
    lsr r25
    brne generic_command
    rcall getaddrlength
    mov r28,r25
    brcs read_command
check_page_length:
    cpi r25,64
    brne bad_eop
    andi r30,0xc0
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
    subi r30,64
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
    /* r18 is always 0x0E. Erase/write hold PGERS/PGWRT until completion.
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
    sbi IO(PORTD),PD2
    sbi IO(UCSRA),TXC
    out IO(UDR),r25
tx_wait:
    sbis IO(UCSRA),TXC
    rjmp tx_wait
    cbi IO(PORTD),PD2
#if MAT_SOFTWARE_RX_GATING
    sbi IO(UCSRB),RXEN
#endif
    ret
getaddrlength:
    /* First two bytes become r25:r24. MOVW copies them into Z without
     * changing Carry/Zero; the fallthrough getch receives byte three. */
    rcall getch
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


.section .version,"a",@progbits
.global urboot_version
.type urboot_version,@object
urboot_version:
    .word 4
    .word 0x9508
    .word 0x4000
.size urboot_version,.-urboot_version




