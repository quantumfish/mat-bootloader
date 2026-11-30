# 1.0.0 UI6 — private prerelease for UI review

The Windows programs are built as 1.0.0. On 2026-11-30, the user authorized
publication to the private GitHub repository. Tag
`guard24-1.0.0-ui6-2026-11-30` includes sources and the Windows EXEs built on
2026-11-18. The executables have not been rebuilt or changed for publication.
This remains a **prerelease**: final GUI and physical batch validation are
pending. Historical verification records retain their original build dates
and local-publication status.

## Local UI revision 6: English App Flasher and batch jobs

App Flasher controls, prompts, progress and application diagnostics are now
in English. The idle **Disconnect** button stays available after discovery,
Program and Verify, and releases the boards to run their applications. During
an operation it becomes **Cancel**. User cancellation does not show an error
dialog. The LED hint appears only for a confirmed selection whose boot profile
enables an LED; faults and unconfirmed selections remove that hint.

**Program matching boards...** previews all discovered port/ID pairs compatible
with the selected MCU and CPU clock. It programs and verifies them sequentially,
stops on the first failure/cancellation, and retains a batch report and each
board's backup/results. The image is frozen before the first board. Other boards
remain held. GUI success retains the loaders until Disconnect.

The bundle adds a console-only `MAT_AppFlasher_CLI_x64.exe`, including automatic
baud, `--port auto`, and `--all-matching`. The AVRDUDE-compatible console is also
rebuilt. See [console usage](../app-flasher/APP_FLASHER_CLI.md).

The offline suite passes 245 tests and 1768 generated clock/profile cases.
Batch ordering, target filtering, image freezing, stale-plan rejection and
first-error/cancel boundaries are covered with simulated connections. The new
revision has **not** completed a physical batch or final GUI programming/Verify
test. Computer Use reported an Escape stop during the previous window test;
no further GUI input was sent. Earlier hardware evidence remains associated
with its own source/executable revision, not this new EXE.

## BootTool

The English form opens a new configuration rather than a fixed JSON file.
It offers all 12 supported MCU names, internal RC, crystal or external clock,
an effective CPU frequency, and supported supply/BOD combinations. Settings
validate when edited or loaded. The CPU list includes 1 MHz; modern AVRs can
use an 8 MHz source divided by eight, with CKDIV8 programmed by the ISP job.
Classic ATmega8/16 use their direct internal 1 MHz RC setting instead.

Local UI revision 1 orders CPU frequencies increasingly, starting with 1 MHz.
Invalid address/pin fields use a pale pink background and a dark red label
beside the existing explanation. A LED/DE pin conflict marks both fields;
correcting the value removes the highlight.
Local UI revision 2 also orders UART baud rates increasingly, starting with
4800; the list still filters out rates unsupported by the selected CPU clock.

`Find programmer` becomes `Stop search` during discovery. There is no separate
Cancel or Validate/Plan button in the GUI. Other detected MCUs, their signatures
and programmers appear in the right column, including when a matching board
is also found. An observed mismatch does not enable programming that target.
Non-programmer COM-port diagnostics do not fill the window.

Factory Program still replaces Flash and EEPROM and performs mandatory Verify.
The existing development build was checked visually for mismatched ATmega328P
detection and Stop search; final 1.0 UI acceptance belongs to the user.

## Automatic UART baud and faster discovery

Local UI revision 3 adds **Auto** UART baud selection to App Flasher (GUI and
its `--baud auto` CLI, now the default). In revision 4 the selected CPU clock
prioritizes rates without excluding the other supported rates. The GUI tries
its last confirmed rate for this port/MCU/clock first within the current run.
Manual selection
remains available. The AVRDUDE-compatible console keeps its numeric `-b` option.

Rate search sends short read-only Discovery range queries separated by BREAK.
A candidate is accepted only after ID discovery, SELECT and exact generated
boot comparison. Discovery reads the known candidate boot locations, including
unused tail bytes (at most 1024 bytes before matching), rather than full Flash.
With incorrect MCU settings a candidate location may lie in application Flash.
Automatic BREAK qualification also rechecks boot bytes. The detected rate is
shown with the board's ID. Program and Verify retain their full Flash reads,
preflight checks, backups and mandatory readback verification.

One connected bus is searched at its first confirmed rate; other nodes on
that bus are then discovered at the same rate. This does not claim discovery
of mixed-rate buses, measurement of CPU frequency or silicon identification.
No loader bytes, fuses, initial 600-baud entry or watchdog rules are changed.

The packaged App Flasher found the Pro Mini at 4800 baud in **11.861 s**,
programmed and verified 8 changed pages, then passed a fresh **32768-byte
Verify**. The preflight backup matched the original Flash, confirming that
the preceding wrong-rate probes did not change it. All 205 offline tests and
1768 exact full/boot-only profile cases passed. The EXE was exercised through
its normal CLI; GUI acceptance remains with the user. Exact hashes and the
retained source-level wire trace are in [the bench evidence](../hardware/auto-baud/README.md).

## Revision 4: discovery timeout and mistaken selections

The GUI backend reproduced the reported 500-ms timeout even with the correct
MCU/clock: missing range replies produced a false ID, followed by a SELECT
that could not answer. Silent discovery ranges now receive one bounded retry
and every candidate needs an independent singleton confirmation before SELECT.
An inconsistent binary walk is restarted at most three times. A briefly busy
CP210x TX queue is allowed to drain before the next 600-baud zero pair. The
500-ms command and 200-ms idle/hold limits remain enforced; writes are never
retried automatically.

Discovery lists compatible MCU/clock profiles even when the chosen settings
are wrong. Program/Verify remain disabled until the selection matches. The
user can correct MCU/clock while retaining the connection. Identical boot
code on several MCU variants is shown as several compatible choices; the
UART protocol does not expose an ISP signature.

The GUI's explicit `All USB-COM adapters` choice lists boards across adapters,
including each port and ID. ISP programmers remain in BootTool. DTR reset
requires a particular port. Multiple-port routing and duplicate IDs are
covered offline; the physical all-adapter check used the one available CP210x.

Revision 4 passes 221 offline tests and 1768 profile cases. The production GUI
worker was exercised at 4800 baud with correct/wrong settings, selection and
LED maintenance. The packaged EXE has separate discovery and complete Flash
Verify evidence. See [revision 4 evidence](../hardware/discovery-fix/README.md).
This does not claim a visual GUI acceptance test.

## Earlier 4800-baud transaction timeout correction

Local UI revision 5 fixes a separate SELECT failure during LED maintenance:
stopping the native BREAK worker could truncate a freshly asserted final LOW.
That final pulse now completes at least 25 ms before the line is released.
The opening log describes the COM connection rather than claiming the selected
MCU is present. Background indication faults preserve discovered boards but
invalidate write readiness. Returning to matching settings and successfully
reselecting restores Program/Verify. See [revision 5 evidence](../hardware/selection-fix/README.md).

The automatic BREAK proof performs two pulses, SYNC, a guard zero, and SELECT.
Its former 200-ms limit incorrectly treated this whole transaction as idle
time. A physical 4800-baud trace received the correct SELECT acknowledgement
but failed at about 201.5 ms. The proof now has a 500-ms overall ceiling, the
same as a normal command. Short-reply deadlines include both request and reply
wire time plus 50 ms for USB/driver polling.

The 200-ms inter-command idle and continuous-BREAK gap checks remain unchanged.
Boot reads use separate transaction deadlines. At 4800 baud each READ carries
at most 128 payload bytes, so it fits within the 500-ms command ceiling.
Lost/late/partial acknowledgements, noise, stalls and cancellation still block
WRITE. There are no automatic write retries. The final SELECT receive time is
preserved so a delayed driver check cannot hide a stale acknowledgement.

## Physical and software evidence

The Pro Mini ATmega328P bench uses 3.3 V, CP210x UART, LED PB5 and no DE output.
Its effective CPU clock is 1 MHz, UART 4800 baud, UBRR=12 and U2X=0.

- Crystal 8 MHz /8: BootTool factory install and verification, application
  upload/readback, then a user-confirmed power cycle under 600-baud zeros.
  All 32768 Flash bytes read back exactly.
- Internal RC 8 MHz /8: LFUSE changed from 7F to 62 and read back through
  ISP; all Flash bytes remained identical. UART register observations confirm
  CLKPR=3 and UBRR=12. Power entry reached the bootloader; the old host then
  exposed the automatic-BREAK timeout described above.
- The corrected packaged console writes actual changed pages, performs its
  mandatory full verification, and then a separate `-Uflash:v` operation
  freshly reads and verifies all 32768 bytes, including the unchanged boot
  region. A full raw read is compared independently by the bench harness.
- Two diagnostic apps check WDT-off handoff: one does not enable/feed WDT;
  the other enables and services it in application code. Clock registers are
  observed before runtime initialization and are never changed by the apps.

[Bench evidence and exact executable hashes](../hardware/low-clock/verification.json)
identify the tested builds. The 1.0 console repeated the actual write and its
mandatory full verification. An extra Verify in that invocation stopped after
17920 bytes because the host idle interval exceeded 200 ms. Its failure is
retained: the source of that host delay was not determined, and the protection
was not weakened. Fresh read-only Verify sessions with both the 1.0 console
and App Flasher EXE then confirmed the entire Flash independently, without
rewriting it. This is not a claim that every attempted invocation succeeded.
App Flasher was exercised through its CLI; a new physical GUI cycle is not
claimed. The GUI is provided for user review.

The release checks comprise 192 App Flasher/console tests, 1768 generated
clock/profile cases, 351 Windows BootTool CLI cases plus native core/form/
discovery tests and all 30 example JSON files, and packaged EXE smoke checks.
Previously completed firmware checks remain applicable: 20 independent 1 MHz
GNU/native comparisons, five instruction/peripheral model geometries, 50 fuse
cases and 2896 unchanged prior clock images. Firmware source bytes are not
changed by this release's timeout or version edits.

## Limits

This bench does not qualify 1.8/2.7 V, all RC voltage/temperature variation,
or 1 MHz on the other MCU families. Earlier MAT ATmega8L and Pro Mini tests
at their stated clocks remain separate evidence. The tested no-DE loader has
250 code bytes; full DE/RE plus LED builds remain exactly 256 bytes, as verified
by independent assembly/model checks. The physical 328P boot reservation is
512 bytes, and the complete reservation is compared.

Changing clock source/divider requires ISP and a matching loader/application.
The UART protocol cannot identify the oscillator, voltage or fuse settings.
See [clock details](clocks.md), [BREAK transport](serial-rs232.md), and
[programmer target detection](programmer-target-detection.md).
