# 1 MHz / 4800 baud bench, 2026-11-18

Pro Mini **ATmega328P**, externally powered at **3.3 V**, CP210x UART,
LED PB5, no DE output. The existing 8 MHz crystal remains on the board;
the final clock source is **internal RC 8 MHz /8** (LFUSE 62).
The last ISP-observed signature was 1E950F; HFUSE DE, EFUSE FD, lock EF.

[verification.json](verification.json) summarizes the evidence and exact EXE
hashes. Source observations retain the hash of their original local report.
The local full logs and Flash backups remain in the bench/job directories;
public copies replace workstation paths with placeholders.

- `quartz-summary.json`: factory installation, application programming and
  user-confirmed power entry under 600-baud zeros with the crystal divided /8.
- `internal-source-switch.json`: ISP changes only LFUSE 7F to 62; complete
  Flash readback is unchanged.
- `candidate-console-cycle.json`: corrected 0.9 console writes eight changed
  pages, performs mandatory verification, and freshly verifies all 32768 bytes.
- `release-program-report.json`: final 1.0 console writes eight pages and
  completes mandatory full verification with the boot region unchanged.
- `release-interrupted-extra-verify.json`: its extra Verify subsequently
  stops at 17920 bytes on the 200-ms host idle guard. No writes occur in that
  stage. The cause of the host scheduling/driver delay was not determined.
- `release-console-fresh-verify.json` and `release-app-verify.json`: new
  read-only sessions with both 1.0 EXEs independently match all 32768 bytes.
  App Flasher is tested through its CLI, not by GUI automation.
- `internal-app-*.json`: CRC-checked diagnostic register/time samples after
  launch. CLKPR=3, UBRR=12, U2X=0. WDT is disabled at handoff in both apps;
  only the positive-control app subsequently enables and services it.

The retained interruption is not discarded or described as a successful
invocation. The 200-ms idle protection remains enabled. The earlier BREAK
qualification timeout is a different issue: that multi-step transaction now
has a 500-ms budget and baud-aware reply timing.

`fixture/` contains the diagnostic app sources and exact tested BIN/HEX files.
Both apps are built for ATmega328P, F_CPU=1000000, normal UART 4800 baud and
LED PB5. `app-off` never feeds/configures WDT during normal operation;
`app-service` enables and feeds WDT after the handoff capture. `f` reads a
33-byte CRC-protected register snapshot, `b` explicitly requests the bootloader
via its mailbox, and `c` requests a WDT reset without the boot mailbox.
No app writes CLKPR. The top two SRAM bytes are reserved for the mailbox
(`__stack=0x08fd`, `__DATA_REGION_LENGTH__=2046`). Application Flash is limited
to 0x7e00 bytes; the whole 512-byte boot reservation is checked.

This no-DE loader contains 250 code bytes. Independent GNU/model tests cover
the complete 256-byte DE/RE+LED configurations. These board tests do not cover
other MCUs, 1.8/2.7 V operation, or RC accuracy across voltage/temperature.
Final UI acceptance and any GitHub publication remain pending user review.
