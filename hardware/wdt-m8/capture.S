/* GPL-3.0. Observe ATmega8/L handoff before avr-libc startup. */
#include <avr/io.h>
#if !defined(__AVR_ATmega8__) || RAMEND != 0x045f || _VECTORS_SIZE != 38
#error This fixture requires the classic ATmega8/L memory and vector layout
#endif
#if _SFR_IO_ADDR(WDTCR) != 0x21 || _SFR_IO_ADDR(MCUCSR) != 0x34
#error Unexpected watchdog/reset I/O layout
#endif
.section .init1,"ax",@progbits
.global fixture_capture
.type fixture_capture,@function
fixture_capture:
    sts boot_reset_flags,r2
    in r24,_SFR_IO_ADDR(MCUCSR)
    sts application_mcucsr,r24
    in r24,_SFR_IO_ADDR(WDTCR)
    sts startup_wdtcr,r24
    /* No watchdog/reset writes, WDR, CALL or RET. Fall through to CRT. */
.size fixture_capture,.-fixture_capture
