/* GPL-3.0. Capture actual boot handoff before CRT, without changing it. */
#include <avr/io.h>
#if !defined(__AVR_ATmega8__) || RAMEND != 0x045f || _VECTORS_SIZE != 38
#error This observer requires ATmega8
#endif
.section .init1,"ax",@progbits
.global fixture_capture
.type fixture_capture,@function
fixture_capture:
    sts boot_reset_flags,r2
    in r24,_SFR_IO_ADDR(MCUCSR)
    sts application_mcusr,r24
    in r24,_SFR_IO_ADDR(WDTCR)
    sts startup_wdtcsr,r24
    in r24,_SFR_IO_ADDR(SPL)
    sts startup_spl,r24
    in r24,_SFR_IO_ADDR(SPH)
    sts startup_sph,r24
.size fixture_capture,.-fixture_capture
