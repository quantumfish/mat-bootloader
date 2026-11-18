# App Flasher console

`MAT_AppFlasher_CLI_x64.exe` is the console-only application loader. Running
it without arguments prints help. `MAT_Guard24_avrdude_x64.exe` remains the
separate [AVRDUDE-compatible interface](AVRDUDE_COMPAT.md) for Arduino IDE and
existing scripts. Both use the same checked programming engine.

Find boards on all USB-COM adapters, automatically detecting UART baud:

```powershell
MAT_AppFlasher_CLI_x64.exe find --port auto --reset-prompt
```

After the prompt appears, power-cycle or RESET the target boards while the
adapters remain connected. Press Enter when the boards have restarted.
The default BREAK mode begins with zeros at 600 baud and checks native BREAK
against a bootloader response. `--break-mode native` and `--break-mode slow-zero`
are explicit overrides. Without `--reset-prompt`, boards must already be in
the loader. No DTR reset is sent to all adapters.

Program one board and perform mandatory verification:

```powershell
MAT_AppFlasher_CLI_x64.exe program --port COM12 --mcu atmega328p --clock 1000000 --baud auto --id 0122E0 --file application.hex --yes-write --reset-prompt
```

Program all discovered boards compatible with the selected MCU and CPU clock:

```powershell
MAT_AppFlasher_CLI_x64.exe program --port auto --mcu atmega328p --clock 1000000 --all-matching --file application.hex --yes-write --reset-prompt
```

Use `verify` instead of `program`, omitting `--yes-write`, for verification
without writing. `--all-matching` also works with a single specified COM port.
An explicit `--clock` is required for batches. `--id` cannot be combined with
`--all-matching`. All rates supported by the selected profile remain available
with an explicit `--baud`; `auto` is the default.

The batch lists its targets, freezes the input image, then selects, programs
and verifies each board sequentially. Boards with an unknown bootloader or
a different MCU/clock profile are excluded. Each board receives the complete
existing preflight, backup, page verification and final Flash verification.
The batch stops on the first error or cancellation; no automatic write retry
or rollback occurs. A retained batch report records completed and failed targets
and links each board's job under `%LOCALAPPDATA%\MAT\AppFlasher\jobs`.

Output is JSON on stdout; progress and diagnostics use stderr. Interactive
reset prompts also write a prompt on stdout. Exit status is 0 on success,
1 on operation failure, and 2 on invalid arguments. Ctrl+C stops further work
and closes the connections; an interrupted application write must be repeated.
The console releases boards when it exits; a new invocation may need RESET
or a power cycle. The GUI holds boards until **Disconnect**.

The search uses the first confirmed baud on each bus; mixed-rate buses are
not enumerated at every rate. An ID is addressed together with its COM port.
UART verifies boot bytes and compatible profiles; it cannot uniquely identify
silicon variants with identical boot images or inspect an application's build
settings. Choose an application compiled for the selected MCU and clock.
EEPROM, fuses and bootloader installation require ISP/BootTool.
