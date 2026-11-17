/* GPL-3.0. These explicitly requested reset helpers never return. */
#include <avr/io.h>
#if !defined(__AVR_ATmega8__) || RAMEND != 0x045f || _SFR_IO_ADDR(WDTCR) != 0x21
#error Unexpected ATmega8 layout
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
    ldi r24,0xd3
    sts RAMEND-1,r24
    ldi r24,0xff
    sts RAMEND,r24
1:  rjmp 1b
.size mat_boot_request,.-mat_boot_request
.section .text.mat_cold_reset,"ax",@progbits
.global mat_cold_reset
.type mat_cold_reset,@function
mat_cold_reset:
    cli
    wdr
    ldi r24,0
    out _SFR_IO_ADDR(MCUCSR),r24
    sts RAMEND-1,r24
    sts RAMEND,r24
    ldi r24,(1<<WDCE)|(1<<WDE)
    ldi r25,(1<<WDE)
    out _SFR_IO_ADDR(WDTCR),r24
    out _SFR_IO_ADDR(WDTCR),r25
1:  rjmp 1b
.size mat_cold_reset,.-mat_cold_reset
