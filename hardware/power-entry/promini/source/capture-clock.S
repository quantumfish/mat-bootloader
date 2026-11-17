/* GPL-3.0. Observe the bootloader handoff before avr-libc initialization. */
#include <avr/io.h>
#if !defined(__AVR_ATmega328P__) || RAMEND != 0x08ff || _VECTORS_SIZE != 104
#error This fixture is specifically for ATmega328P, not ATmega328PB
#endif
#if _SFR_MEM_ADDR(WDTCSR) != 0x60 || _SFR_IO_ADDR(MCUSR) != 0x34
#error Unexpected watchdog/reset layout
#endif
.section .init1,"ax",@progbits
.global fixture_capture
.type fixture_capture,@function
fixture_capture:
    sts boot_reset_flags,r2
    in r24,_SFR_IO_ADDR(MCUSR)
    sts application_mcusr,r24
    lds r24,_SFR_MEM_ADDR(WDTCSR)
    sts startup_wdtcsr,r24
    lds r24,_SFR_MEM_ADDR(CLKPR)
    sts startup_clkpr,r24
    in r24,_SFR_IO_ADDR(SPL)
    sts startup_spl,r24
    in r24,_SFR_IO_ADDR(SPH)
    sts startup_sph,r24
    /* Deliberately no WDR, watchdog write, reset flag clear, CALL or RET. */
.size fixture_capture,.-fixture_capture
