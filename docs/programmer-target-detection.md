# Programmer target detection

BootTool keeps the observed ISP signature when AVRDUDE rejects a different
selected MCU. The right-hand summary shows the detected MCU family, signature,
programmer type and USB/COM endpoint. It distinguishes a different MCU from a
missing or invalid response. Unknown signatures are shown numerically.

The summary scrolls and retains other observed MCUs when a compatible target
is also found. Quick search still stops at the first compatible target; only
actually checked devices are reported. `Find all programmers` checks the rest.
Non-programmer COM ports still do not add GUI diagnostic noise.

Detection uses the pinned AVRDUDE's read-only `-n -v` operation. Only the
observed `Device signature` line is parsed; the expected-part error is ignored.
Blank, malformed and conflicting signatures are not accepted. A displayed
signature never overrides a backend failure or enables programming a different
target. No `-F`, erase, memory write, or identity reservation is added.

The names ATmega8/8L and ATmega16/16L/16A deliberately group devices sharing a
signature. Voltage grades and physical board clock still cannot be identified
from these bytes.

On 2026-11-18, the development EXE was checked on the Pro Mini ATmega328P via
USBasp. Selecting ATmega8L showed `ATmega328P (signature 1E 95 0F)` and kept
Program/Verify disabled. Selecting ATmega328P enabled them after successful
discovery. The actual `Stop search` button stopped a full search and returned
to `Find programmer`. Automated tests also cover multiple mismatched devices,
unknown/shared signatures and a matching target alongside other MCUs.

Included in the local 1.0.0 build. Final UI acceptance and GitHub publication
remain pending user review; see [release notes](release-1.0.0.md).
