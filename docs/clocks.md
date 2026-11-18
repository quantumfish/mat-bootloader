# CPU clock, UART and fuses

BootTool 1.0.0 offers CPU frequencies **1, 3.6864, 4, 7.3728, 8, 12 and
16 MHz**. CLI profiles also support 20 MHz where the MCU/source permits it.
The value is the effective CPU frequency after the system divider. Neither
BootTool nor App Flasher measures the physical oscillator frequency.

## Clock sources and division

| MCU family | Internal RC CPU choices | External source at 1 MHz CPU |
|---|---|---|
| ATmega8/8L, ATmega16/16L/16A | Direct 1 or 8 MHz setting | 1 MHz crystal or external signal; no system CKDIV8 |
| ATmega88/88P, ATmega168/168P, ATmega328/328P/328PB | 8 MHz RC, or RC divided by 8 to 1 MHz | Direct 1 MHz source, or 8 MHz crystal/signal divided by 8 |

Modern CKDIV8 applies to the system clock **regardless of its source**. At
reset it loads CLKPS=3 (divide by 8); with CKDIV8 unprogrammed it loads CLKPS=0.
The loader preserves this value. The GUI automatically chooses divider 8 for
modern internal RC at 1 MHz. For an 8 MHz crystal select CPU 1 MHz and divider
8 explicitly. Other divided frequencies are not exposed in this release.
The underlying protected CLKPR mechanism supports more divisors.
[Microchip: CLKPR and CKDIV8](https://onlinedocs.microchip.com/oxy/GUID-0EC909F9-8FB7-46B2-BF4B-05290662B5C3-en-US-12.1.1/GUID-8196B547-A17E-48C0-91B3-B770D85348E5.html).

Examples with EESAVE off and WDTON unprogrammed:

| Profile | LFUSE | HFUSE | EFUSE |
|---|---|---|---|
| ATmega328P, internal RC / 8, CPU 1 MHz, BOD off | 62 | DE | FF |
| ATmega328P, 8 MHz low-power crystal / 8, CPU 1 MHz, BOD 2.7 V | 7F | DE | FD |
| ATmega8L, direct internal RC 1 MHz, BOD 2.7 V | A1 | DE | Not present |

Fuse values depend on the selected MCU and settings; the table is not a
universal command to program them. The 88/168 family puts BOD and boot-size
bits in different fuse bytes from the 328 family. BootTool derives those
bytes separately. Source crystal frequency determines CKSEL, while the
frequency after division determines UART and boot-loop timing.

The application must be compiled with the effective `F_CPU`. Changing source
or CKDIV8 needs ISP; application upload through UART cannot write fuses.
Existing JSON without `clock.divider` means divider 1. New profiles store
`clock.hz` as CPU frequency and `clock.divider` as 1 or 8.

## Voltage and oscillator limits

- ATmega8L, ATmega16L and ATmega16A require at least 2.7 V; ordinary ATmega8
  and ATmega16 require at least 4.5 V. Choosing 1 MHz does not lower the
  datasheet supply limit of an older part.
- Modern profiles allow 1.8 V with CPU at most 4 MHz and full-swing disabled.
- The program conservatively requires at least 4.5 V above 8 MHz CPU.
- BOD 2.7 V requires declared nominal supply at least 3.0 V; BOD 4.0/4.3 V
  requires at least 4.6 V. Thus 1.8 and 2.7 V profiles use BOD off.
- 8L/16L stop at 8 MHz; 8/16/16A at 16 MHz; modern parts at 20 MHz. The
  ATmega328PB has no full-swing oscillator: 20 MHz requires an external
  clock signal, not a 20 MHz crystal. The GUI stops at 16 MHz.

Internal RC frequency is nominal and depends on calibration, voltage and
temperature. The divider error filter below does not include oscillator or
peer UART error. In particular ATmega8 loads the 1 MHz calibration value on
reset; choosing its 8 MHz RC setting does not add an OSCCAL calibration routine
to the 256-byte bootloader. Physical serial qualification is required.
[ATmega8/L datasheet, clock sources](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/Atmel-2486-8-bit-AVR-microcontroller-ATmega8_L_datasheet.pdf),
[ATmega16A datasheet](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/Atmel-8154-8-bit-AVR-ATmega16A_Datasheet.pdf),
[ATmega48A/PA/88A/PA/168A/PA/328/P datasheet](https://ww1.microchip.com/downloads/en/DeviceDoc/ATmega48A-PA-88A-PA-168A-PA-328-P-DS-DS40002061B.pdf).

## Normal UART only

`U2X=0` throughout. A listed baud is allowed when the nearest integer
`UBRR = round(F_CPU / (16 * baud)) - 1` is in 0..255 and the nominal baud
error is at most 2%. BootTool patches this operand for every generated image.

| CPU, MHz | Allowed baud rates |
|---|---|
| 1 | 4800 |
| 3.6864 | 4800, 9600, 19200, 38400, 57600, 115200, 230400 |
| 4 | 4800, 9600, 19200, 250000 |
| 7.3728 | 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800 |
| 8 | 4800, 9600, 19200, 38400, 250000 |
| 12 | 4800, 9600, 19200, 57600, 250000 |
| 16 | 4800, 9600, 19200, 38400, 250000 |
| 20 | 9600, 19200, 38400, 57600, 115200, 250000 |

At 1 MHz, UBRR=12 gives approximately 4807.69 baud (+0.16%). Normal-mode
9600 does not meet the filter. The UART speed is separate from the **600-baud
zero stream** used to enter and hold the loader. The host restores the selected
UART speed before sending protocol commands. Reads at 4800 baud use at most
128 payload bytes per transaction to preserve the 500-ms command deadline.

App Flasher receives the CPU frequency explicitly; matching boot bytes does
not measure it. Different clock/baud pairs can share UBRR. It does not identify
clock source, prescaler or fuses over UART. For a 1 MHz board, for example:

```powershell
MAT_Guard24_avrdude_x64.exe -pm328p -P COM12 -b4800 -xclock=1000000 -xreset=prompt -xbreak=slow-zero -Uflash:w:application.hex:i
```

The Pro Mini ATmega328P bench at 3.3 V has verified 1 MHz / 4800 baud
with both an 8 MHz crystal /8 and internal RC /8. Other MCUs, lower supplies
and RC voltage/temperature variation are not covered by that board test.
See [1.0 verification and limits](release-1.0.0.md).
