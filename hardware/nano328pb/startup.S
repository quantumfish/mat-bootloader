/* GPL-3.0. Guard24 application startup, ATmega328PB only.
 * This .init3 fragment falls through into avr-libc initialization.
 */
#include <avr/io.h>
#if !defined(__AVR_ATmega328PB__)
#error This bench startup requires ATmega328PB
#endif
#if RAMEND != 0x08ff || _VECTORS_SIZE != 180 || _SFR_MEM_ADDR(WDTCSR) != 0x60 || _SFR_IO_ADDR(MCUSR) != 0x34
#error Unexpected ATmega328PB memory/watchdog/vector layout
#endif
#if _SFR_MEM_ADDR(UCSR0A) != 0xc0 || _SFR_MEM_ADDR(UCSR0B) != 0xc1 || _SFR_MEM_ADDR(UCSR0C) != 0xc2 || _SFR_MEM_ADDR(UBRR0L) != 0xc4 || _SFR_MEM_ADDR(UBRR0H) != 0xc5 || _SFR_MEM_ADDR(UDR0) != 0xc6
#error Unexpected ATmega328PB UART0 layout
#endif
#if _SFR_IO_ADDR(DDRD) != 0x0a || _SFR_IO_ADDR(PORTD) != 0x0b || _SFR_IO_ADDR(TIFR0) != 0x15 || _SFR_IO_ADDR(TCCR0A) != 0x24 || _SFR_IO_ADDR(TCCR0B) != 0x25 || _SFR_IO_ADDR(TCNT0) != 0x26 || _SFR_IO_ADDR(OCR0A) != 0x27
#error Unexpected ATmega328PB GPIO/timer0 layout
#endif
.section .init3,"ax",@progbits
.global bench_early_init
.type bench_early_init,@function
bench_early_init:
    cli
    sts boot_reset_flags,r2
    in r24,_SFR_IO_ADDR(MCUSR)
    sts application_mcusr,r24
    clr r24
    out _SFR_IO_ADDR(MCUSR),r24
    wdr
    ldi r24,(1<<WDCE)|(1<<WDE)
    ldi r25,(1<<WDE)|(1<<WDP2)|(1<<WDP1)
    sts _SFR_MEM_ADDR(WDTCSR),r24
    sts _SFR_MEM_ADDR(WDTCSR),r25
.size bench_early_init,.-bench_early_init
