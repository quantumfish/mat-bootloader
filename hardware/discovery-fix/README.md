# 4800-baud discovery and mistaken profile selection

Local UI revision 4, 2026-11-18. GitHub publication remains on hold.

The Pro Mini ATmega328P bench uses CP210x COM12, internal RC 8 MHz /8
(effective 1 MHz), 4800 baud, 3.3 V, LED PB5, no DE, ID `0122E0`.
No firmware or fuse writes are needed for these discovery fixes.

## Reproduced failure

The production GUI Service reproduced the 500-ms SELECT timeout **with the
correct MCU and clock selected**. Two short range replies were missing at
the old receive deadline. Treating each silence as definite absence advanced
the binary search past the real ID and produced false candidate `280000`.
The subsequent SELECT could not receive an acknowledgement. The wrong MCU
shown in the user's screenshot was therefore not the sole explanation.

Discovery now budgets request/reply wire time plus 100 ms, repeats a silent
range once after a fresh BREAK, and confirms a candidate in its singleton
range before SELECT. An inconsistent walk restarts, at most three times;
persistent losses stop discovery. These bounded read-only retries do not
retry a WRITE or relax the 500-ms command / 200-ms idle protections.

A separate run caught CP210x's TX queue briefly remaining nonempty between
600-baud zero pairs. The sender now waits boundedly for drain, without
enqueuing a second pair. Its independent hold-gap limit remains enforced.

## Selection and enumeration

Auto baud treats selected MCU/clock as priority hints, then tries the other
supported rates. Discovery checks the known candidate boot locations
(256/256/512 bytes, at most 1024 bytes before a match), rather than full Flash.
A wrong geometry can make a candidate location fall inside application Flash;
only a complete exact generated boot match is accepted.

The result lists all compatible MCU/clock profiles. Some devices, including
328/328P/328PB, have identical boot bytes; this is compatibility information,
not an invented silicon identity or measured clock. A mismatch stays visible
and blocks Program/Verify until the user corrects the selection. The GUI can
change MCU/clock while retaining the connection and loader hold.

The explicit `All USB-COM adapters` choice opens each USB serial adapter and
lists boards with their port and ID. All opened adapters hold BREAK before
the single power/reset prompt. Selection routes by both port and ID, so equal
IDs on different adapters are distinct. USBasp/STK500 remain ISP devices in
BootTool. DTR reset requires a specific COM port. Within one bus discovery
uses the first responding baud; mixed-rate bus enumeration is not claimed.

## Evidence boundaries

Retained Service traces exercise the same worker and serial backend used by
the GUI, including selection, LED indication and correction without release.
The all-adapter physical check has one available CP210x; multiple adapters,
duplicate IDs, cancellation and per-port failures are tested offline.
Packaged EXE checks use its normal CLI, not simulated visual GUI interaction.
The final independent Verify compares all 32768 Flash bytes, including the
unchanged boot reservation. Exact results and hashes are in `verification.json`.
Original failed traces are retained alongside the successful runs.
