# BootTool 0.8.1 — configuration UI

BootTool starts with a new, unsaved configuration. It does not load a JSON
file automatically. The file path appears only after Open/Save; the redundant
read-only profile-name field has been removed. All built-in UI text is English.

All twelve MCU variants remain selectable during programmer discovery.
Changing MCU cancels the old scan and queues a scan for the new selection;
a result for the previous MCU cannot enable programming. Editing is still
blocked during actual Program/Verify operations.
Ordinary COM-port probing does not appear in the GUI log. A new search clears
the previous search log; validation errors use a dialog and status text.

The clock source has three choices: **Internal RC (8 MHz)**, **Crystal**,
and **External clock**. Internal RC fixes the frequency to its nominal 8 MHz
setting. For an external source, the GUI offers **3.6864, 4, 7.3728, 8, 12,
and 16 MHz**, filtered by MCU grade. The UART crystal values are exact;
3.686 and 7.373 are not substituted for 3.6864 and 7.3728.

Supply is a drop-down: **1.8, 2.7, 3.3, or 5 V**, filtered by MCU voltage
grade. ATmega328PB includes 2.7 V. Below 2.7 V, the modern family is limited
to a maximum of 4 MHz and low-power crystal/external-clock operation; 8 MHz
internal RC cannot be selected at that voltage. The existing conservative
tool limit of at least 4.5 V above 8 MHz remains. BOD options follow the
declared supply and required threshold margin; at 1.8 V BOD must be Off.
The program does not measure the physical voltage or clock.

Internal RC uses CKSEL=0100 / SUT=10 for ATmega8/16 (LF=E4 with BOD off),
and CKSEL=0010 / SUT=10 for modern parts (LF=E2, CKDIV8 disabled).
CKOPT/full-swing is disabled. Watchdog and boot-protection settings are
unchanged. Sources: [ATmega8/L](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/Atmel-2486-8-bit-AVR-microcontroller-ATmega8_L_datasheet.pdf),
[ATmega16A](https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/Atmel-8154-8-bit-AVR-ATmega16A_Datasheet.pdf),
[ATmega328PB internal RC](https://onlinedocs.microchip.com/oxy/GUID-0EC909F9-8FB7-46B2-BF4B-05290662B5C3-en-US-12.1.1/GUID-D084206C-C921-4579-905A-F3D6344F9881.html).

RC frequency is nominal and affects UART accuracy. No oscillator measurement
or OSCCAL calibration is performed. In particular, classic ATmega8/16 loads
the factory 1 MHz calibration on reset; this release does not install the
separate 8 MHz calibration byte. Internal RC operation has software checks,
not a hardware UART qualification. Use a crystal/external clock for the
previously qualified configurations.

JSON outside the GUI lists is rejected explicitly, without changing the file
or silently selecting another frequency. Existing CLI support for 20 MHz
is retained for scripts; 20 MHz is not offered by this GUI.

UART uses only normal speed (**U2X=0**), the nearest 8-bit UBRR, and a maximum
nominal divider error of **2%**. Oscillator tolerance is additional, not covered
by this numeric limit. App Flasher and Console 0.8.1 use the same rule.

| CPU MHz | UART baud choices |
|---|---|
| 3.6864 | 9600, 19200, 38400, 57600, 115200, 230400 |
| 4 | 9600, 19200, 250000 |
| 7.3728 | 9600, 19200, 38400, 57600, 115200, 230400, 460800 |
| 8 | 9600, 19200, 38400, 250000 |
| 12 | 9600, 19200, 57600, 250000 |
| 16 | 9600, 19200, 38400, 250000 |
| 20 (CLI) | 9600, 19200, 38400, 57600, 115200, 250000 |

For example, 16 MHz / 9600 uses UBRR=103, giving about 9615.38 baud (+0.16%).
4 MHz / 38400 and 12 MHz / 38400 are excluded from normal mode by the 2% limit;
supporting those pairs would require U2X or a relaxed error policy.
See the [Microchip UART divider equations](https://onlinedocs.microchip.com/oxy/GUID-0EC909F9-8FB7-46B2-BF4B-05290662B5C3-en-US-12.1.1/GUID-C6DF07D3-4166-4FB9-B91E-F42E313ABF6B.html).

Modern MCU factory CKDIV8 is explicitly disabled by the installer. Thus the
selected clock is the CPU frequency after fuse programming. Internal RC uses
LF=E2 (bit 7 set, CKDIV8 unprogrammed), not the factory divided 1 MHz setting.

Validation covers the real form handlers, all MCU transitions, internal-RC
fuse bytes and JSON round-trips, voltage limits, and unchanged generated boot
bytes for previously supported clock/baud pairs. Assembly preprocessing now
accepts rounded divisors; runtime instructions and layout are unchanged apart
from the configured UBRR immediate. 70 new normal-UART GNU/native comparisons
retain 256-byte images. No board is reprogrammed as part of this update.
