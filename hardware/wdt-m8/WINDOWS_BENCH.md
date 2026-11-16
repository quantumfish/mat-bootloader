# Reproducing the MAT ATmega8L Windows EXE qualification

`verify_windows_bench.py` is the published source-checkout version of the
executed qualification harness. It keeps the test sequence and assertions,
adapting only input paths, USBasp selection and executable locations. It is
not a standalone test contained entirely in the binary release ZIP.

Use a checkout of this release, Python with `app-flasher/requirements.txt`,
the native `app-flasher/build/mat_profile.dll`, and the pinned release EXEs.
Build the native profile library with the app-flasher build tools. Obtain the
pinned AVRDUDE backend in `boottool/deps` using the normal BootTool preparation
steps. Build the two fixture HEX files with `hardware/wdt-m8/build.py`, or put
the release copies in `hardware/wdt-m8/hex/atmega8l-off.hex` and
`atmega8l-service.hex`. The harness checks all executable, DLL, fixture and
backend hashes; it stops on a mismatch. Build receipts are not required.

The files in `fixtures/expected-factory-010012.*.bin` are known factory output,
not board backups: Flash contains the factory jump, an otherwise erased
application area and the personalized bootloader. EEPROM contains address 1
and erased bytes. Their fixed hashes are checked. Optional `--factory-flash`
and `--factory-eeprom` select copies of these exact files.

The physical setup is MAT ATmega8L, 7.3728 MHz, 3.3 V, DE on PD2, LED on PD5,
ID `010012`, factory fuses `BF/CE/EF`, serial 115200 baud and an FT232/RS-485
adapter. This adapter uses the explicit `slow-zero` BREAK mode (continuous
zero bytes at 300 baud while holding). Entry uses external RESET through a
read-only USBasp signature command under that hold. A power cycle alone does
not guarantee entry. Choose the specific USBasp bus/device, not an ambiguous
generic `usb` address. This script never writes bootloader, EEPROM or fuses.

First run the offline check; it opens no port and launches no EXE:

```powershell
python hardware/wdt-m8/verify_windows_bench.py --port COM14 --check-only `
  --boottool-exe C:/release/MAT_BootTool_x64.exe `
  --app-flasher-exe C:/release/MAT_AppFlasher_x64.exe `
  --console-exe C:/release/MAT_Guard24_avrdude_x64.exe
```

For hardware qualification, replace `--check-only` with `--yes-write`, add
`--usbasp-port usb:002:010` (using the actual explicit address), and choose a
new output directory below `hardware/wdt-m8`, for example
`--output-dir hardware/wdt-m8/reproduction-01`. This overwrites the application
with the two published test fixtures and leaves the WDT-off fixture running.
Use `--initial off` only if that exact fixture is already installed; otherwise
the initial read must match the known factory image. No automatic retries or
original memory dumps are made. Console readbacks stay in RAM; reports retain
hashes and the application observations.

The published report records the original local report/harness SHA-256 and
the adapted harness SHA-256. Local user paths are replaced with placeholders.
The factory-install proof is separate: this test does not reread all EEPROM
or reprogram fuses. GUI worker behavior is exercised, but the report does not
claim a visual GUI test.
