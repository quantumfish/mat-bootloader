# Nano ATmega328PB: bench application and hardware evidence

This is the application tested on 15 November 2026 with an ISP-confirmed
ATmega328PB (`1E9516`), 16 MHz / 5 V / UART 250000 8N1. The C and assembly
sources are byte-identical to the tested inputs. `source-manifest.json` records
their hashes and the portable build-script hash. No personalized factory image,
identity allocator, memory backup or device-specific installation script is
included. The recorded ID identifies this test run, not an ID to reuse on boards.

## Wiring and build

- Nano D1/PD1 TX and D0/PD0 RX connect to an RS-485 transceiver with automatic
  direction; shared GND. The transceiver must pass a sustained BREAK.
- CNTR440 firmware 39 connects to the RS-485 bus. USBasp was used for initial
  installation and read-only ISP reset/signature checks while BREAK was held.
- LED is D5/PD5, active high, toggled every 500 ms (one full cycle per second).
  PD2 is neither configured nor driven. No DE GPIO is used by this application.
- No unsolicited startup bytes are sent. Watchdog remains enabled and is fed
  by the main loop, not an interrupt handler.
- For direct Nano USB through CH340, disconnect the external RS-485 converter
  from D0/D1 as done in the successful USB test; avoid competing RX/TX drivers.

From the repository root, with Python 3 and AVR GCC supporting ATmega328PB:

```powershell
python hardware/nano328pb/build_app.py --toolchain-dir C:/tools/avr-gcc/bin
python hardware/nano328pb/bench_protocol.py
```

Alternatively put AVR tools on PATH or set `AVR_TOOLCHAIN` to their bin
directory. Build outputs go to `hardware/nano328pb/build`; override with
`--output-dir`. The script checks the repository helper against the frozen
`request_boot.S`, uses `-mmcu=atmega328pb`, and verifies the PB vector table,
application limit and reserved mailbox. `--help` performs no compilation.
The original build used AVR GCC 16.1.0 and produced 742 Flash bytes; its report
is [evidence/build-original.json](evidence/build-original.json). The portable
builder was also run with that toolchain and reproduced the exact tested HEX
and BIN hashes: [evidence/build-portable.json](evidence/build-portable.json).
ELF debug paths differ between directories; the program bytes match.

The assembly `.init3` fragment saves Guard24's reset flags from r2, captures
and clears MCUSR, then selects an approximately one-second watchdog timeout.
The linker sets stack top `08FD`, data SRAM length 2046 and application Flash
limit `7E00`. SRAM `08FE..08FF` is reserved for the boot-request mailbox. The
application-side boot request never returns. These sources target PB; changing
the uploader's `-p` argument cannot adapt P interrupt vectors to PB.

## Application protocol

After boot exit, send one byte and wait for the complete reply:

| Byte | Command |
|---|---|
| `70` / `p` | Ping/status |
| `73` / `s` | Status, echoes `s` |
| `62` / `b` | Reply, then mailbox + watchdog request to enter Guard24 |

The reply is 17 bytes: ASCII `N328`, version `01`, echoed command, reset flags
from r2, application MCUSR, little-endian 32-bit request count, little-endian
32-bit uptime in milliseconds, CRC-8/SMBUS of the first 16 bytes. The polynomial
is `07`, initial value `00`. `bench_protocol.py` validates these fields without
opening hardware. Its standalone output is synthetic, not test evidence.

The `b` response waits for TXC before requesting reset. After receiving it,
the host holds BREAK through reset and enters Guard24 normally. Timer polling
can lose ticks during sustained traffic, so uptime is diagnostic.

## Recorded checks and limits

Sanitized, compact primary reports are under [evidence/](evidence/). Each report
includes the original report SHA-256 and a relative source name. Local absolute
paths and the CNTR440 UID are removed; stage outcomes, tested addresses, memory
hashes, counters and exit codes are retained. Reports describe completed tests,
not a promise that every hardware/driver configuration is equivalent.

| Report | Checks |
|---|---|
| `factory-02.json` | Factory installation + verification, PB signature, fuse/lock settings |
| `smoke-01.json` | Discovery, exact boot profile, Flash/INFO, BREAK, read boundaries, keepalive |
| `program-01.json` | Six changed pages, page zero last, full Verify, application/watchdog/mailbox return |
| `upper-pages-01.json` | Patterns and restoration at `6F80`, `7000`, `7D80`; all Flash checked |
| `guards-01.json` | Invalid ID/CRC/commands, protected writes, truncated page, BREAK recovery |
| `console-01.json` | Earlier 0.6.0 build: six read/write/Verify/-n/mismatch cases, clean binary stdout |
| `usb-02.json` | Earlier build, CH340/COM26 DTR + BREAK without ISP: console operations and GUI worker hold |
| `usb-final-03.json` | Final 0.6.0 EXE with explicit 16 MHz: real write/Verify/read/-n/restore, GUI hold, backup files absent |
| `metadata-01.json` | ISP signature/fuses/lock and all 1024 EEPROM bytes verified |

The initial console test used CNTR440 through both its specialized transport
and ordinary COM9; entry used ISP-generated reset under held BREAK. A later
test used the Nano's CH340 on COM26 with DTR-reset under BREAK and **no ISP**.
The same packaged EXE discovered the ID, read all Flash, programmed a test page
with Verify and HEX output, confirmed `-n` sent no WRITE, and restored/verified
the known application with raw output. The production GUI `Connection` worker
also found and verified the board, held BREAK for four seconds, and continued
reading. The application answered PING after release.

The **final 0.6.0 build**, after current-only boot matching and explicit clock
selection were added, passed 120 automated tests covering 760 generated
MCU/clock/baud/DE/LED profiles. Its console EXE SHA-256 is
`16c5d0587493abba05120d4aa7492ca47f4993aa12e280ea5a32daba3f69a992`.
It then repeated all four USB console operations with `-xclock=16000000L`:
discovery/full read, one-page write with Verify/HEX read, `-n` leaving that
pattern unchanged, and one-page restoration with Verify/raw read. Both write
jobs were checked for absence of before/after backup files with `backup=none`.
The current GUI `Connection` worker also used explicit `cpu_hz=16000000` for
find/Verify, four-second BREAK hold and continued full-Flash reading. The
restored application replied to PING. [usb-final-03.json](evidence/usb-final-03.json)
records all five successful stages and the original report hash; the older
`console-01` and `usb-02` reports retain their original build hash as history.

The first direct-USB attempt failed with external RS-485 wires still attached
to D0/D1. The user removed those wires; the full USB test then passed without
software changes. This qualifies this CH340/driver/wiring combination, not all
USB-UART adapters. Actual Arduino IDE upload and a complete Arduino core/sketch
remain untested; the `.init3` Arduino helper was compiled offline for PB.
User-observed one-second D5 heartbeat is separate from boot-selection blinking,
which was exercised at protocol level but not visually confirmed.

Use [the console instructions](../../app-flasher/AVRDUDE_COMPAT.md) to upload a
newly built application after installing a suitable Guard24 loader. Flash writes
require a prepared board and correct application; this directory's build and
decoder commands themselves do not access hardware.
