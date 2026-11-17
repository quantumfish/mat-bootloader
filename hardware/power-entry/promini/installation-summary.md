# Pro Mini ATmega328P, 3.3 V / 8 MHz — bench installation

ISP installation completed successfully on 2026-11-17 at 14:04:19
Asia/Novosibirsk (07:04:19 UTC). The user explicitly authorized flashing the
replacement Pro Mini and supplied its voltage and clock.

- Programmer: USBasp serial `0001`, actual ISP SCK 8000 Hz.
- Silicon signature: `1E 95 0F`, consistent with the requested ATmega328P.
- Personalized ID: `0112E1`, CRC `DF`, reserved by the unchanged production
  BootTool identity API in the shared journal (slot 70369).
- Boot code: exactly 256 contiguous bytes at `7E00..7EFF`; the rest of the
  minimum 512-byte boot section is erased FF. Boot UART 250000, DE PD2,
  active-high LED PB5/D13. WDT is disabled on application handoff.
- Test application: W328 v1 p/s/b/c and WCLK v2 f observer, requested UART
  38400, LED D13 changes state every 500 nominal ms. No normal WDT service
  or clock-register writes. The ATmega328P's unsupported XFDCSR is never read.
- EEPROM: bus address 1 in byte zero, all remaining 1023 bytes FF.
- Fuses before: LF/HF/EF `FF/DA/FD`, lock `CF`.
- Fuses after: LF/HF/EF `FF/DE/FD`, lock `EF`. Only HF was written; BOD
  remains 2.7 V, WDTON remains unprogrammed, ISP remains enabled.

[Installation report](install-01.json) records normal AVRDUDE verify
and a separate complete 32768-byte Flash / 1024-byte EEPROM read-and-compare.
All four backend sessions exited successfully. Boot protection was set only
after complete memory readback passed, then fuse/lock bytes were read again.
No retry, rollback, original-memory backup, or signature override was used.

Full Flash SHA-256:
`0c2f9d8e60a4325123ca54b0c736ec02ee175af3106e08f74fb5f8dc4223df0e`.
EEPROM SHA-256:
`5446826e1ded6249879d44afb1ec661b904fb2cd71e9d721a7abfffb3e0837da`.

The exact-image model passed the protocol baseline and the additional
[600-baud entry audit](firmware/entry-verification.json): approximately
47.2 ms initial quiet window, six zero-train phases, continuous and paired
zero streams, SELECT, and WDT-off application return. These are model results.

## Physical UART and power-entry result

The user confirmed ISP disconnected, separate board power retained, and CP210x
connected to RXI/D0, TXO/D1 and GND with DTR/RTS disconnected. The onboard LED
was observed blinking at its normal approximately 500 ms per state.

[UART baseline 01](uart-baseline-01.json) passed at 38400 on COM12:
CRC-valid p and two WCLK v2 f replies, CLKPR=0, UBRR0=12 with U2X clear,
startup/live WDTCSR=06 (WDE/WDIE both clear), no normal application WDT service,
and 5030 nominal ms over 5.05397 host seconds. The diagnostic correctly reports
XFDCSR unsupported on this ATmega328P, rather than reading the reserved address.

[Power cycle 01](power-cycle-01.json) **PASS_POWER_ENTRY**, completed
2026-11-17 at 14:11:36 Asia/Novosibirsk (07:11:36 UTC):

- The PC sent repeated zero-byte pairs at requested 600 baud through COM12.
- While transmission was active, the user confirmed removing only Pro Mini
  power for three seconds and restoring it. The bridge remained USB-powered;
  ISP was disconnected and no RESET was pressed.
- After stopping zeros and restoring 250000, a single direct SELECT+SYNC
  (`E1 12 01 DF 30 20`) succeeded. All 32768 Flash bytes were then read and
  matched the installed full image and boot hashes above.
- No native BREAK, DTR reset, mailbox command, memory write, port reopen, or
  automatic retry occurred. The initial token contains neither observer
  re-entry command b/c, and received zero bytes cannot request re-entry.
- After idle timeout, the application returned on 38400 with WDT disabled,
  CLKPR=0, UBRR0=12, and 5026 nominal ms over 5.05596 host seconds. The slow
  application behavior previously observed on the Nano did not recur here.
- 1241 zero pairs were sent; no stream receive error or unsolicited byte was
  reported. The handle was closed successfully at completion.

This is a successful hardware test on this Pro Mini/CP210x setup. It does not
establish the cause of the previous Nano failure or qualify every supported
MCU/adapter. The user confirmed the supply operation; zero-volt POR and the
physical UART waveform/FIFO timing were not independently measured. Timed
pacing remains explicitly labeled `drain_unproven` in the retained report.

The board is left running the installed diagnostic application with normal
LED timing. Flash, EEPROM and fuses were not modified by the UART tests.
The old Nano was left with its retained diagnostic application as recorded
in the 2026-11-16 bench summary. No production application or GitHub release
was changed as part of this bench installation and test.
