# MAT ATmega8L, 3.3 V / 7.3728 MHz — power-entry bench

ISP installation, UART baseline, runtime WRITE/VERIFY/HOLD, initial entry
after an explicit watchdog reset, and two consecutive physical power-entry cycles passed
on 2026-11-17. An earlier physical power-entry attempt did not pass; both
attempts are retained below rather than treating this as a clean sweep.

## Installed image

- MAT ATmega8L, signature `1E9307`, USBasp serial `0000`, actual SCK 8000 Hz.
- Strictly 256 contiguous boot bytes at `1F00..1FFF`; UART 115200,
  DE+/RE PD2, active-high LED PD5, WDT disabled on application handoff.
- Unique ID `01132E`, CRC `00`, reserved using the unchanged production
  BootTool identity API, UTC20 slot 70446. EEPROM byte zero is bus address 1;
  all other 511 bytes are FF.
- LFUSE/HFUSE `BF/CE` unchanged; lock `EF` restored after complete memory
  verification. No fuse writes, signature override, automatic retry or rollback.
- Diagnostic application: 866 bytes, UART 38400, RS-485 DE PD2, LED PD5
  changes state every 500 nominal ms. Timer1 measures application uptime;
  normal execution neither enables nor services WDT.

[ISP report](install-01.json): normal AVRDUDE verify and independent
read-and-compare of all 8192 Flash bytes and 512 EEPROM bytes passed. Protection
was applied only after those comparisons, then fuse/lock bytes were reread.

Full Flash SHA-256:
`1fe9ef51acbdb4b0ff796e1eca020503f339f7ed8b2c45c39b2ed05c8a9ba599`.
Boot code SHA-256:
`242d835fcce125b5c7b40ad153bfb502e6e542aa5de90bf9b28a71f2b493965f`.
EEPROM SHA-256:
`c12ed693a77ddf44a7a4c912f93c6ad2378b57b2c02f722169e7f432795dcfae`.

## Software validation

[Exact-image model](firmware/verification.json) passed all 124 application
pages, discovery/SELECT, malformed commands and frame errors, EEPROM-busy
handling, boot protection and WDT-off return. [Entry audit](firmware/entry-verification.json)
passed quiet startup and continuous/paired 600-baud zeros.

[Independent audit](review-exact.json) passed 144 zero-stream phase cases,
24 additional runtime/FE/partial-write cases and 16 raw/protected-address
cases. Its measured executable quiet window is 25.039–25.281 ms, separate
from hardware oscillator startup delay. LOW qualification takes approximately
2.133 ms at this clock. These are model measurements, not oscilloscope results.

## Physical RS-485 baseline

The user confirmed FT232 plus RS-485 converter connected to MAT A/B.
[Baseline report](uart-baseline-01.json) passed on COM14 at 38400:
CRC-valid p and two WCLK v3 f responses; startup/live WDTCR=06 (WDE clear),
UBRR=11 with U2X clear, no application watchdog service, and 5045 nominal ms
over 5.0525 host seconds. No BREAK, reset, mailbox, SELECT or memory writes
were used in this baseline.

ATmega8 has no CLKPR/XFDCSR; the observer explicitly marks these unsupported.
It does not read reserved addresses to infer such registers.

The separate Pro Mini/CP210x COM12 setup and USBasp serial 0001 were untouched.
Production Windows applications and GitHub releases were not changed.

## Physical power-entry attempts

The user confirmed ISP disconnected and separate MAT power retained. FT232
remained USB-powered and its RS-485 converter remained connected to A/B.
Neither attempt used native BREAK, RESET/DTR, a mailbox command, memory
writes, an automatic retry, or a COM-port reopen.

[Power cycle 01](power-cycle-01.json) did not confirm entry: direct
SELECT timed out after the stream stopped. The application subsequently
answered normally at 38400, with reset flags 05 (PORF/BORF), WDTCR 06 and
normal timer rate 0.998507. All 1252 zero pairs and the failure are retained.
The app uptime suggested application startup near the end of the zero stream;
this suggested testing a longer post-power-on hold, but does not establish
the first failure's cause or the physical supply waveform.

[Power cycle 02](power-cycle-02.json) **PASS_POWER_ENTRY**, completed
2026-11-17 at 14:42:32 Asia/Novosibirsk:

- The user switched MAT power off for 3 seconds, restored it, waited 5 seconds,
  and confirmed. The host retained the 600-baud zero stream for another 1000 ms
  after processing that confirmation before stopping it.
- 1731 zero pairs were sent. No received bytes/errors occurred during this
  stream. After restoring 115200, the single direct SELECT+SYNC token
  `2E 13 01 00 30 20` succeeded and all 8192 Flash bytes matched the installed
  image, including all 256 boot bytes.
- After idle timeout the application answered at 38400 with startup/live
  WDTCR 06, reset flags 0C and 5045 nominal ms over 5.053017 host seconds.
  The slow application behavior previously seen on the discarded Nano
  did not occur on this MAT.
- The COM handle closed successfully. No memory changes occurred in this
  physical power-entry test.

[Power cycle 03](power-cycle-03.json) repeated the same procedure at
the user's request and **PASS_POWER_ENTRY**, completed at 14:53:23
Asia/Novosibirsk. The bridge sent 13443 zero pairs while awaiting the physical
confirmation, with no received bytes or UART error flags. Single direct
SELECT and full 8192-byte readback matched exactly. The application returned
with WDTCR 06 and 5043 nominal ms over 5.053661 host seconds (ratio 0.997890).
The handle closed successfully. Cycles 02 and 03 are two consecutive passing
physical runs; the earlier cycle 01 failure remains retained above.

The executable startup window remains approximately 25 ms; the 5-second user
wait was a test procedure for keeping the host signal active after power
restoration, not an added application startup delay. Two successful physical
cycles on this board/adapter are not an exhaustive reliability qualification.
The supply waveform and UART pin timing were not measured independently;
timed transport pacing remains explicitly marked `drain_unproven`.

## Other hardware checks

[Runtime report](runtime-01.json) **PASS_RUNTIME_WRITE_VERIFY_HOLD_WDT_OFF**:

- Explicit observer `b` requested mailbox entry; this was kept separate from
  evidence of physical power entry.
- Full Flash and EEPROM bus address 1 were checked before writing. A distinct
  64-byte pattern was written to unused application page 1EC0 and read back.
  The page was then restored to FF and all 8192 Flash bytes compared again.
  Both writes completed and the boot image remained unchanged.
- 61 successful SYNC exchanges held the selection for 5 seconds. LED light
  itself was not visually confirmed by the user during this interval.
- A 2-second 600-baud HOLD sent 60 pairs; direct reselect and full Flash read
  passed. Idle exit then produced a valid WDT-off observer baseline with
  normal timer ratio 0.998577.

[Initial WDR-path report](cold-reset-01.json)
**PASS_WDR_600_INITIAL_DETECTOR**: observer `c` cleared the mailbox and requested
a watchdog reset. The first 600-baud burst began 10.53 ms after the valid reply;
after 60 pairs, direct SELECT and full 8192-byte comparison passed. This tests
the initial detector after WDR, not POR or mailbox entry. The application
then ran with WDT disabled and normal timer ratio 0.998499.

The board is left running the installed diagnostic application. Its final
Flash exactly matches the installed package; EEPROM and fuses were unchanged
by all serial tests. All reports and test sources are retained in this bench.

## Coverage of the two distinct firmware implementations

Both entries below are actual hardware runs of the new initial-entry-window
bootloader, not only emulator results. Their MCU signatures, exact image
hashes and full serial readback reports were rechecked after MAT cycle 03.

| Hardware | Signature | Clock | Code | Physical entry transport |
|---|---|---|---|---|
| MAT ATmega8L | 1E9307 | 7.3728 MHz | Classic8, 256 bytes at 1F00 | FT232 + RS-485, COM14 |
| Pro Mini ATmega328P | 1E950F | 8 MHz | Modern AVR, 256 bytes at 7E00 | CP210x + UART, COM12 |

The Pro Mini's [physical report](../promini/power-cycle-01.json)
is PASS_POWER_ENTRY: zeros at 600 baud during the user-operated supply cycle,
direct SELECT, all 32768 Flash bytes matched, followed by WDT-off application
return with normal timer rate. Its exact code SHA-256 is
`06c1b2269855d5d797ffe077641970b8952dcfb6b385f6fa855f0fdd1731943d`,
from source SHA-256
`7f45d35c396460be85e7ded0fffa32b47a16c2603c44599350b5647e13fd39e0`.
MAT uses a different Classic8 source SHA-256
`d85522106e64a8a41301bb0541c62eecce6e474fdece363b0dec1a5fd72a5d48`
and the different exact code SHA listed above. The modern 328P image uses
256 code bytes within its minimum 512-byte boot section, with the remaining
256 bytes erased; the code itself is contiguous.

Hardware coverage is these two chips and these clock/transport profiles.
It does not claim hardware coverage of every other supported MCU or pin/
clock configuration. In particular, the discarded Nano ATmega328PB's failed
physical power-entry experiments are not counted as passing 328P evidence.
