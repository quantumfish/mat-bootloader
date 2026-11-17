# 0.9.0 — 1 MHz support and search controls

This is the candidate preceding 1.0. New 1 MHz profiles have passed software
verification; they have not yet been qualified on physical boards.

## Windows applications

BootTool no longer has a Cancel button. `Find programmer` becomes `Stop search`
while discovery runs, then `Stopping...` until its worker exits. Cancelling
search clears a queued rescan. Programming and verification have no interrupt
button; closing the window during either operation asks the user to wait.
The factory programming sequence still includes mandatory verification.

Settings validate immediately. The English form starts with a new configuration,
allows MCU selection, and loads JSON only when requested. Known 0.8.1/0.8.2 r7
JSON source identities are refreshed in memory because their existing machine
code is unchanged; arbitrary source hashes and historical firmware remain
unsupported. Loading a file never rewrites it automatically.

All three programs now support a **1 MHz CPU and 4800 baud**, with normal UART
mode (`U2X=0`, UBRR=12, nominal error +0.16%). At 4800 baud, App Flasher and the
AVRDUDE-style console split long reads into 128-byte transactions so every
command retains the existing 500-ms limit. Flash pages remain unchanged.

## Clock selection

- ATmega8/8L/16/16L/16A use their direct 1 MHz internal RC setting. There is
  no CKDIV8 system fuse on these devices.
- ATmega88/88P/168/168P/328/328P/328PB can use internal 8 MHz RC divided by 8,
  or an 8 MHz crystal/external signal divided by 8. BootTool programs CKDIV8.
- `CPU clock` always means the frequency after the divider. For example,
  select CPU `1 MHz`, source `Crystal`, divider `8 (8 MHz -> 1 MHz)` for
  an existing 8 MHz crystal. Direct 1 MHz external sources use divider 1.
- The new divider control deliberately supports only 8 MHz -> 1 MHz.
  Hardware also allows other system prescalers; this release does not expose
  arbitrary divided frequencies.
- At less than 2.7 V, supported modern MCUs are limited to a CPU clock of
  4 MHz or less, low-power crystal mode, and BOD off. Classic MCU voltage
  grades remain enforced. See [clock and fuse details](clocks.md).

The application must be compiled for the effective CPU clock. UART upload
cannot change fuses. Changing CKDIV8 or clock source requires ISP and a new
matching bootloader image. Internal RC has voltage/temperature/calibration
error in addition to the UART divider error; it is not a precision crystal.

## Boot code and verification

The code with DE/RE and LED remains exactly **256 bytes** for all five code
geometries. The 1 MHz operands reduce the BREAK qualification counter and the
modern initial-window counter; the modern branch uses carry on underflow so
an arbitrary counter residue cannot extend the window indefinitely. CKDIV8
is preserved through entry and application handoff. WDT-off, DISCOVERY,
selection, protection, READ and page WRITE remain present.

Passed checks include:

- 20 independent GNU AVR assemblies versus the native image generator at
  1 MHz: five geometries, DE on/off and LED on/off.
- Existing instruction/peripheral models, unmodified: protocol, malformed
  packets, Flash protection, reset/WDT handoff, representative power-on
  phases under 600-baud zeros, and repeated BREAK from active/parked states.
- Fuse derivation for all 12 MCU names, internal/crystal/external sources,
  supported divider choices, and invalid combinations.
- 2,896 prior clock/baud/DE/LED/polarity images compared byte-for-byte with
  0.8.2: complete Flash, EEPROM and fuses are unchanged.
- Windows native/core/form tests, 351 CLI cases and all 30 example JSON files; 188 App
  Flasher/console tests, including complete low-baud programming and verify
  with simulated wire time; packaged EXE help/version/preflight checks.

Detailed evidence: [1 MHz models and generated images](../boottool/refs/one-mhz-verification.json),
[unchanged previous images](../boottool/refs/existing-clocks-verification.json).

These checks do not replace board tests. The earlier 600-baud entry tests on
MAT ATmega8L at 7.3728 MHz and Pro Mini ATmega328P at 8 MHz remain relevant
to those unchanged images. New internal-RC/divide-by-eight operation,
low-voltage behavior and the updated visual interface need physical/desktop
confirmation before assigning version 1.0.
