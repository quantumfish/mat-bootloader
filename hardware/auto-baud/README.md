# Automatic baud and boot-only discovery, 2026-11-18

Bench: Pro Mini ATmega328P, internal RC 8 MHz /8 (CPU 1 MHz), 3.3 V,
CP210x on COM12, UART 4800 baud, ID `0122E0`, LED PB5, no DE output.
Boot and fuse values were not changed. The diagnostic application explicitly
enters the existing loader through its mailbox/WDT command; this is not a new
power-cycle or DTR-entry test.

The source-level read-only test deliberately probes 115200 and 250000 before
4800. Only range queries are transmitted at the wrong speeds. It then
discovers the ID, compares the exact boot section, qualifies native BREAK,
holds the node and selects it again. No application READ is issued. Its wire
trace and timings are retained in `source-probe.json`.

The actual Windows App Flasher EXE is exercised through its normal CLI with
`--baud auto`: Find, Program with mandatory verification, then a fresh Verify.
These are not GUI mouse/keyboard tests. See `verification.json` for the exact
EXE hash, outcomes, time measurements and links to the individual reports.
The program's preflight backup is compared to the original full Flash to
check that the preceding read-only rate probes left application bytes intact.

The first transition implementation stopped/restarted slow-zero and hit its
200 ms transition limit before a range query. That failed read-only attempt
is preserved as `previous-transition-failure.json`. The corrected version
keeps the 600-baud stream running and changes its eventual restore rate.
Existing stop/drain, session timeout and no-write-retry guards remain active.

Offline tests cover all supported rate candidates, two-node discovery,
cancel/unplug/driver failure, port/reset-line preservation, the GUI command
path, and exact boot matching for 1768 MCU/clock/baud/GPIO profiles. No physical
claim is made for other rates, MCUs, adapters or mixed-rate RS-485 buses.
