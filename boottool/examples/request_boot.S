/*
 * ATmega8 / ATmega16 application-side request for MAT Guard24. GPL-3.0.
 * Derived from the MAT record218 mailbox example. Link INTO THE APPLICATION.
 * Fixed ABI: SRAM 0x045E=D3, 0x045F=FF; no linker reservation required.
 * The function never returns. Finish EEPROM writes and release RS-485 first.
 * ATmega8 requires the profile's WDTON fuse. ATmega16 has no WDTON fuse;
 * this function explicitly enables the shortest watchdog reset timeout.
 */
#include <avr/io.h>
#if (!defined(__AVR_ATmega8__) && !defined(__AVR_ATmega16__) && !defined(__AVR_ATmega16A__)) || RAMEND != 0x045f || _SFR_IO_ADDR(WDTCR) != 0x21
#error ATmega8/16 SRAM and Watchdog layout required
#endif
#if defined(WDCE)
#define MAT_WDT_CHANGE WDCE
#else
#define MAT_WDT_CHANGE WDTOE
#endif
.section .text.mat_boot_request,"ax",@progbits
.global mat_boot_request
.type mat_boot_request,@function
mat_boot_request:
    cli
    wdr
    ldi r24,(1<<MAT_WDT_CHANGE)|(1<<WDE)
    ldi r25,(1<<WDE)
    out _SFR_IO_ADDR(WDTCR),r24
    out _SFR_IO_ADDR(WDTCR),r25
    /* These writes may destroy the old application stack: no CALL/RET/IRQ
     * or WDR is permitted afterward. Only the hardware reset can continue. */
    ldi r24,0xd3
    sts RAMEND-1,r24
    ldi r24,0xff
    sts RAMEND,r24
1:
    rjmp 1b
.size mat_boot_request,.-mat_boot_request
