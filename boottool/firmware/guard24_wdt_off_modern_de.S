/* Initial BREAK window, continuous 256-byte budget; GPL-3.0.
 * Silicon evidence: hardware/power-entry. See provenance for exact code hashes. */
/* GPL-3.0. MAT Guard24 WDT-off modern/de, release 0.8.
 * Derived from Stefan Rueger urboot and the preserved MAT Guard24 sources.
 * WDT is enabled at 1 second in the loader and disabled on application handoff.
 * WDTON must be unprogrammed (1), where present. Interrupts remain disabled.
 * No urclock metadata. Full DE/LED code stays within 256 bytes.
 * Y=0x28 before entry, Y=0x88 for the UART; X supplies the initial window.
 * A bounded initial RX window accepts 600-baud zeros before application entry.
 * See tools/prepare_wdt_templates.py and refs/wdt-off-provenance.json.
 */
#include <avr/io.h>
#define IO(reg) _SFR_IO_ADDR(reg)
#ifndef START
#if FLASHEND == 0x7fff
#define START 0x7e00
#else
#define START (FLASHEND+1-256)
#endif
#endif
#ifndef BAUD_RATE
#define BAUD_RATE 115200
#endif
#ifndef MAT_DE_DDR
#define MAT_DE_DDR DDRD
#endif
#ifndef MAT_DE_PORT
#define MAT_DE_PORT PORTD
#endif
#ifndef MAT_DE_BIT
#define MAT_DE_BIT 2
#endif
#ifndef MAT_LED_ENABLED
#define MAT_LED_ENABLED 1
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
#define MAT_SOFTWARE_RX_GATING 1
#if F_CPU == 1000000UL
#define MAT_BREAK_DECREMENT 8
#elif F_CPU > 16000000UL
#define MAT_BREAK_DECREMENT 3
#else
#define MAT_BREAK_DECREMENT 4
#endif
#ifndef MAT_DEVICE_ID
#define MAT_DEVICE_ID 0x123456
#endif
#ifndef MAT_DEVICE_CRC
#define MAT_DEVICE_CRC 0x8a
#endif
#define MAT_DISCOVERY_MODE 1
#if !defined(__AVR_ATmega88__) && !defined(__AVR_ATmega88P__) && !defined(__AVR_ATmega168__) && !defined(__AVR_ATmega168P__) && !defined(__AVR_ATmega328__) && !defined(__AVR_ATmega328P__) && !defined(__AVR_ATmega328PB__)
#error Unsupported modern AVR
#endif
#if BAUD_RATE != 4800 && BAUD_RATE != 9600 && BAUD_RATE != 19200 && BAUD_RATE != 38400 && BAUD_RATE != 57600 && BAUD_RATE != 115200 && BAUD_RATE != 230400 && BAUD_RATE != 460800 && BAUD_RATE != 250000
#error Unsupported baud
#endif
#if MAT_LED_ENABLED && _SFR_IO_ADDR(MAT_DE_PORT) == _SFR_IO_ADDR(MAT_LED_PORT) && MAT_DE_BIT == MAT_LED_BIT
#error LED and DE must be independent GPIO
#endif
#define MAT_ERROR_PARK frame_error_abort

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
    
    sbi IO(MAT_DE_DDR),MAT_DE_BIT
    ldi r19,0x18
    ldi r28,0x28
    in r2,IO(MCUSR)
    ldi r30,lo8(RAMEND-1)
    ldi r31,hi8(RAMEND-1)
    
    
    ld r26,Z+
    ld r27,Z
    rcall spm_wait  /* read-only wait: zero YH and invalidate mailbox via stack */
    out IO(MCUSR),r29
    
    adiw r26,45
    /* Preserve mailbox C/Z while setting WDT OFF with the 1s prescaler.
     * XH=86 is also the bounded initial countdown; XL may be arbitrary. */
    ldi r27,0x86
    std Y+56,r19
    std Y+56,r27
    sbrc r2,EXTRF
boot_jump:
    rcall boot_enable
    sbrc r2,WDRF
    breq boot_jump
mailbox_done:
initial_wdt_disable:
park:
led_selected_off:
#if MAT_LED_ENABLED
#if MAT_LED_ACTIVE_HIGH
    cbi IO(MAT_LED_PORT),MAT_LED_BIT
#else
    sbi IO(MAT_LED_PORT),MAT_LED_BIT
#endif
#endif
    std Y+57,r29
park_high:
    /* Only ZH is fixed. All 256 possible ZL residues are admitted. */
    mov r31,r19
break_low:
park_low:
.global initial_wait_value
initial_wait_value:
#if F_CPU == 1000000UL
    sbiw r26,8
    brcs high_dispatch
#else
    sbiw r26,1
    breq high_dispatch
#endif
    sbic IO(PIND),PD0
    rjmp park
    wdr
.global break_decrement
break_decrement:
    sbiw r30,MAT_BREAK_DECREMENT
    brcc park_low
boot_enable:
    
    out IO(SPL),r19

watchdog_setting:
    /* Initial Y=28: WDTCSR enable, retaining the unconditional preset.
     * Runtime Y=88: UCSR0A, where 18 only writes read-only status bits.
     * Neither path enables UART RX before BREAK/EEPROM release. */
    std Y+56,r19
    ldi r28,0x88
uart_baud_value:
    ldi r24,(MAT_UART_DIV-1)
    std Y+60,r24
break_wait_release:
    
    wdr
    sbis IO(EECR),EEPE
    sbis IO(PIND),PD0
    rjmp break_wait_release
    
    rcall rww_enable
eeprom_snapshot:
    out IO(EEARH),r29
    out IO(EEARL),r29
    sbi IO(EECR),EERE
select_start:
    
    rcall getaddrlength
select_id0:
    subi r26,(MAT_DEVICE_ID & 255)
select_id1:
    sbci r27,((MAT_DEVICE_ID >> 8) & 255)
select_id2:
    sbci r25,((MAT_DEVICE_ID >> 16) & 255)
    
    rcall getselect_tail
mode_dispatch:
    
    cpse r25,r29
    brcc select_crc
    brcc select_start
range_lower:
    cpi r25,MAT_DISCOVERY_MODE
    brne park
    rcall putch
selected_first_command:
select_crc:
    sbci r27,MAT_DEVICE_CRC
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
    
    rcall getch
getselect_tail:
    rcall getch
    movw r26,r24
getch:
    ldd r16,Y+56
    bst r16,RXC0
    brtc getch
    
    wdr
    
    mov r24,r25
    ldd r25,Y+62
    sbrs r16,FE0
    ret
frame_error_abort:



high_dispatch:
rjmp_application:
    brts park
    rjmp mat_application_wrap

generic_command:
get_sync:
    rcall getch
    movw r30,r26
    cpi r25,0x20
bad_eop:
    
    brne MAT_ERROR_PARK
putch:
#if MAT_SOFTWARE_RX_GATING
    
    std Y+57,r28
#endif
    sbi IO(MAT_DE_PORT),MAT_DE_BIT
    std Y+56,r16
    std Y+62,r25
tx_wait:
    ldd r16,Y+56
    sbrs r16,TXC0
    rjmp tx_wait
    cbi IO(MAT_DE_PORT),MAT_DE_BIT
#if MAT_SOFTWARE_RX_GATING
    rjmp uart_restore_return
#endif
command_dispatch:
    subi r25,2
bad_command:
    
    brcs MAT_ERROR_PARK
    lsr r25
    brne generic_command
    rcall getaddrlength
    brcs read_command
check_page_length:
    cpi r25,SPM_PAGESIZE
    brne bad_eop
    andi r26,256-SPM_PAGESIZE      ; align saved raw WRITE address only
#if SPM_PAGESIZE == 128
    ldi r30,0                        ; sign-bit loop: 0 through 126
#else
    ldi r30,0xc0                     ; carry loop: C0 through FE
#endif
    
receive_page:
fill_page:
    
    rcall getch
    rcall getch
    movw r0,r24
    ldi r24,1
    rcall ub_spm
    subi r30,-2
#if SPM_PAGESIZE == 128
    brpl receive_page                ; final offset 128 sets N
#else
    brcs receive_page                ; FE - FE = 0 clears carry after 32 words
#endif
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
    out IO(SPMCSR),r24
    spm
spm_wait:
    
    in r29,IO(SPMCSR)
    andi r29,1
    brne spm_wait
ub_ret:
uart_restore_return:
    /* Runtime Y=88: enable normal RX/TX. Initial Y=28: CLKPR=61;
     * an unarmed write with CLKPCE=0 cannot change the prescaler. */
    std Y+57,r19
    ret

read_command:
    rcall get_sync
read_loop:
    in r25,IO(EEDR)
    sbrs r31,7
    lpm r25,Z+
    rcall putch
    subi r24,1                       ; get_sync shifted READ length here
    brne read_loop
    ret

.section .wrap,"a",@progbits
.global mat_application_wrap
mat_application_wrap:
