/* GPL-3.0. Isolated P fixture: reset through the initial entry window.
 * This is not the valid-mailbox boot request. It never returns.
 * The application has finished its UART reply before calling this helper.
 */
#include <avr/io.h>
#if !defined(__AVR_ATmega328P__) || RAMEND != 0x08ff || _SFR_MEM_ADDR(WDTCSR) != 0x60
#error This experiment requires ATmega328P
#endif
.section .text.mat_cold_reset,"ax",@progbits
.global mat_cold_reset
.type mat_cold_reset,@function
mat_cold_reset:
    cli
    wdr
    ldi r24,0
    out _SFR_IO_ADDR(MCUSR),r24
    sts RAMEND-1,r24
    sts RAMEND,r24
    ldi r24,(1<<WDCE)|(1<<WDE)
    ldi r25,(1<<WDE)
    sts _SFR_MEM_ADDR(WDTCSR),r24
    sts _SFR_MEM_ADDR(WDTCSR),r25
1:
    rjmp 1b
.size mat_cold_reset,.-mat_cold_reset
