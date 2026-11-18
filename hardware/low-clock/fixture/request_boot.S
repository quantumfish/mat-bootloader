/*
 * ATmega8/16/88/168/328 application-side request for MAT Guard24. GPL-3.0.
 * Derived from the MAT record218 mailbox example. Link INTO THE APPLICATION.
 * Fixed ABI: SRAM RAMEND-1=D3, RAMEND=FF; no linker reservation required.
 * The function never returns. Finish EEPROM writes and release RS-485 first.
 * This helper explicitly enables the shortest watchdog reset timeout.
 * The WDT-off boot profile requires WDTON unprogrammed where present.
 */
#include <avr/io.h>
#if defined(__AVR_ATmega8__) || defined(__AVR_ATmega16__) || defined(__AVR_ATmega16A__)
#if RAMEND != 0x045f || _SFR_IO_ADDR(WDTCR) != 0x21
#error Unexpected legacy SRAM or watchdog layout
#endif
#define MAT_WDT_REGISTER WDTCR
#define MAT_WDT_EXTENDED 0
#elif defined(__AVR_ATmega88__) || defined(__AVR_ATmega88P__) || defined(__AVR_ATmega168__) || defined(__AVR_ATmega168P__) || defined(__AVR_ATmega328__) || defined(__AVR_ATmega328P__) || defined(__AVR_ATmega328PB__)
#if _SFR_MEM_ADDR(WDTCSR) != 0x60
#error Unexpected modern watchdog layout
#endif
#define MAT_WDT_REGISTER WDTCSR
#define MAT_WDT_EXTENDED 1
#else
#error Unsupported MCU: choose the same MCU as the installed Guard24 profile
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
#if MAT_WDT_EXTENDED
    sts _SFR_MEM_ADDR(MAT_WDT_REGISTER),r24
    sts _SFR_MEM_ADDR(MAT_WDT_REGISTER),r25
#else
    out _SFR_IO_ADDR(MAT_WDT_REGISTER),r24
    out _SFR_IO_ADDR(MAT_WDT_REGISTER),r25
#endif
    /* These writes may destroy the old application stack: no CALL/RET/IRQ
     * or WDR is permitted afterward. Only the hardware reset can continue. */
    ldi r24,0xd3
    sts RAMEND-1,r24
    ldi r24,0xff
    sts RAMEND,r24
1:
    rjmp 1b
.size mat_boot_request,.-mat_boot_request
