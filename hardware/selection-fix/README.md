# UI revision 5: profile round trip and native BREAK completion

2026-11-18, local build only. The same Pro Mini ATmega328P / internal
1 MHz / 4800 baud / CP210x COM12 bench is used. No firmware/fuse writes.

The old production Service reproduced the user's SELECT timeout after
successful discovery and selection. The trace shows the native hold worker
asserting a new BREAK immediately before its owner stopped the worker. The
final LOW was cut short. A UART framing error can then return the loader to
PARK without completing a valid BREAK entry, and the next SELECT has no reply.

NativePulseHold now finishes the last LOW for at least 25 ms from assertion
completion before normal I/O is allowed. Cancellation/driver errors still
stop the worker, and the independent 200-ms scheduling limit remains. Tests
cover stopping both immediately after the initial assertion and during the
next periodic assertion. No write retry or command timeout increase is added.

The GUI no longer clears discovered boards on a background indication fault.
It invalidates the current selection confirmation and blocks Program/Verify
until an explicit selection has been verified again. Compatible profile
information survives, so switching from 1 MHz to 4 MHz and back can recover.
The opening log names only the COM port and search baud; it does not present
the user's initial MCU/clock hints as detected hardware.

The retained before/after traces use the production Service with delayed
selection, repeated 1 MHz / 4 MHz / 1 MHz transitions, and background LED
maintenance. Tk tests also inject an indication failure and verify that the
board survives and the programming button requires successful reconfirmation.
The source Service passed the repeated selection test. The subsequent GUI
showed successful discovery at 4800 baud and enabled programming after the
user selected ATmega328P / 1 MHz. No final GUI Verify was completed: Computer
Use reported a physical Escape stop. UI revision 6 then added English text,
Disconnect and batch jobs. Its offline checks and the outstanding hardware/UI
checks are recorded separately in verification.json; this is not a claim of
a hardware pass for the newly packaged EXE.
