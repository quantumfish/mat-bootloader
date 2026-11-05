AVRDUDE 8.1-mat-sck1, local source modification, 2026-11-03

The original AVRDUDE 8.1 source is retained in sources/avrdude-8.1.tar.gz.
usbasp.c replaces src/usbasp.c; mat_usbasp_sck.h is copied into src/.
The unified diff is avrdude-8.1-mat-sck1.patch. Original copyright notices
remain in the modified source. This is not an unmodified official binary.

New extended parameter: -x mat_sck=auto|software|legacy.
auto attempts SETISPSCK once, accepts legacy only for an empty reply or
LIBUSB_ERROR_PIPE; disconnect, timeout, access, malformed/status errors fail.
software requires a successful SETISPSCK response.
legacy sends no SETISPSCK. All three MAT modes skip optional GETCAPABILITIES
and apply only to SPI targets, with no 3 MHz support.
MAT_USBASP_SCK markers report the outcome; actual clock is unknown in legacy.
The policy is shared with tests/test_usbasp_sck.c (injected USB transport).

MAT BootTool freezes the detected mode before ID reservation and target
writes, checks target signature and complete readback, and requires an
identical second complete read for legacy. It never retries erase/write.
Old VID/PID 03EB:C7B4 uses an explicit AVRDUDE configuration inheriting USBasp;
the default classic VID/PID 16C0:05DC is also recognized. Ambiguity is refused.

This backend is built with libusb 1.0.28 only. ArduinoISP uses native Windows
serial support. Optional HIDAPI, FTDI, readline, ELF and serialport libraries
are disabled because they are not needed by the supported operations.
Compiler warnings about disabled FTDI programmers are expected upstream
feature notices. MAT BootTool itself builds with warnings treated as errors.

libusb/libusb-1.0.a and libusb.h originate from the official 1.0.28 MinGW64
release; corresponding source and license are in sources/libusb-1.0.28.tar.bz2.
WinFlexBison 2.5.25 is retained as a build-only archive. build-inputs.json
records official URLs and hashes; those older releases publish no GitHub
asset digest, so these hashes are local pins, not independent signatures.

Rebuild with Python 3.12+ and w64devkit 2.11.0:
powershell -NoProfile -File tools/build_backend.ps1 -CompilerBin C:/w64devkit/bin
powershell -NoProfile -File tools/build_windows.ps1 -Compiler C:/w64devkit/bin/gcc.exe -Windres C:/w64devkit/bin/windres.exe -Objdump C:/w64devkit/bin/objdump.exe
The backend PE timestamp may change on rebuild; the script updates payload
pins before the wrapper is compiled. No hardware is accessed by these scripts.
