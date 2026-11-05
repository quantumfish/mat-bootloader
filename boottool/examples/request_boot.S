/*
 * ATmega8 application-side request for MAT BUS256. GPL-3.0.
 * Derived from the MAT record218 mailbox example. Link INTO THE APPLICATION.
 * Fixed ABI: SRAM 0x045E=D3, 0x045F=FF; no linker reservation required.
 * The function never returns. Finish EEPROM writes and release RS-485 first.
 * WDTON must be programmed for the installed BUS256 bootloader.
 */
#include <avr/io.h>
#if !defined(__AVR_ATmega8__) || RAMEND != 0x045f || _SFR_IO_ADDR(WDTCR) != 0x21
#error Fixed ATmega8 SRAM and Watchdog layout required
#endif
.section .text.mat_boot_request,"ax",@progbits
.global mat_boot_request
.type mat_boot_request,@function
mat_boot_request:
    cli
    wdr
    ldi r24,(1<<WDCE)|(1<<WDE)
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
