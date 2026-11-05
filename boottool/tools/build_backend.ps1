[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$CompilerBin)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$compiler = [IO.Path]::GetFullPath($CompilerBin)
$env:PATH = $compiler + ';' + $env:PATH
$sourceArchive = Join-Path $root 'backend/sources/avrdude-8.1.tar.gz'
$inputPins = Get-Content -LiteralPath (Join-Path $root 'backend/local-input-pins.json') -Raw | ConvertFrom-Json
foreach ($item in $inputPins.PSObject.Properties) {
    if ((Get-FileHash -LiteralPath (Join-Path $root $item.Name) -Algorithm SHA256).Hash -ine $item.Value) {
        throw "Backend input hash mismatch: $($item.Name)"
    }
}
if ((Get-FileHash -LiteralPath $sourceArchive -Algorithm SHA256).Hash -ine '2d3016edd5281ea09627c20b865e605d4f5354fe98f269ce20522a5b910ab399') { throw 'Upstream source hash mismatch' }
$flexArchive = Join-Path $root 'backend/sources/win_flex_bison-2.5.25.zip'
if ((Get-FileHash -LiteralPath $flexArchive -Algorithm SHA256).Hash -ine '8d324b62be33604b2c45ad1dd34ab93d722534448f55a16ca7292de32b6ac135') { throw 'WinFlexBison hash mismatch' }
$build = Join-Path $root 'build/backend'
$source = Join-Path $build 'avrdude-8.1'
$flex = Join-Path $build 'winflexbison'
New-Item -ItemType Directory -Force -Path $build | Out-Null
# Python data-only extraction; no downloads, installers, drivers, or hardware.
@'
from pathlib import Path
import sys,tarfile,zipfile
r=Path(sys.argv[1]); b=r/'build/backend'
with tarfile.open(r/'backend/sources/avrdude-8.1.tar.gz') as t: t.extractall(b,filter='data')
with zipfile.ZipFile(r/'backend/sources/win_flex_bison-2.5.25.zip') as z:
    for n in z.namelist():
        p=Path(n); assert not p.is_absolute() and '..' not in p.parts
    z.extractall(b/'winflexbison')
'@ | python - $root
if ($LASTEXITCODE -ne 0) { throw 'Cannot extract source/build tools' }
Copy-Item -LiteralPath (Join-Path $root 'backend/usbasp.c') -Destination (Join-Path $source 'src/usbasp.c')
Copy-Item -LiteralPath (Join-Path $root 'backend/mat_usbasp_sck.h') -Destination (Join-Path $source 'src/mat_usbasp_sck.h')
Copy-Item -LiteralPath (Join-Path $root 'backend/mat_usbasp_port.h') -Destination (Join-Path $source 'src/mat_usbasp_port.h')
$libusb = (Join-Path $root 'backend/libusb').Replace('\','/')
$cmake = Join-Path $compiler 'cmake.exe'
$argsConfigure = @('-S', $source, '-B', (Join-Path $build 'cmake'), '-G', 'MinGW Makefiles',
    "-DCMAKE_C_COMPILER=$compiler/gcc.exe", "-DCMAKE_MAKE_PROGRAM=$compiler/mingw32-make.exe",
    '-DCMAKE_BUILD_TYPE=Release', '-DEXTRA_VERSION_SUFFIX=-mat-sck2', '-DSWIG_EXECUTABLE=SWIG_EXECUTABLE-NOTFOUND',
    "-DFLEX_EXECUTABLE=$flex/win_flex.exe", "-DBISON_EXECUTABLE=$flex/win_bison.exe", "-DCMAKE_C_FLAGS=-I`"$libusb`"",
    "-DHAVE_LIBUSB_1_0=$libusb/libusb-1.0.a", '-DCMAKE_EXE_LINKER_FLAGS=-static',
    '-DCMAKE_C_STANDARD_LIBRARIES=-lkernel32 -luser32 -lgdi32 -lwinspool -lshell32 -lole32 -loleaut32 -luuid -lcomdlg32 -ladvapi32 -lsetupapi -lcfgmgr32')
foreach ($lib in @('LIBUSB','LIBUSB_WIN32','LIBELF','LIBHIDAPI','LIBFTDI','LIBFTDI1','LIBREADLINE','LIBSERIALPORT')) {
    $argsConfigure += "-DHAVE_${lib}=HAVE_${lib}-NOTFOUND"
}
& $cmake @argsConfigure
if ($LASTEXITCODE -ne 0) { throw 'Backend configure failed' }
& $cmake --build (Join-Path $build 'cmake') --parallel 4
if ($LASTEXITCODE -ne 0) { throw 'Backend compilation failed' }
Copy-Item -LiteralPath (Join-Path $build 'cmake/src/avrdude.exe') -Destination (Join-Path $root 'deps/avrdude.exe')
$config = [IO.File]::ReadAllText((Join-Path $build 'cmake/src/avrdude.conf')) + @'

# MAT 8.1-mat-sck2: old USBasp VID/PID, same SPI protocol.
programmer parent "usbasp"
    id = "mat_usbasp_oldvid";
    desc = "MAT USBasp old VID/PID";
    usbvid = 0x03eb;
    usbpid = 0xc7b4;
;

'@
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $root 'deps/avrdude.conf'), $config, $utf8)
$pinPath = Join-Path $root 'win/backend.lock.json'
$pin = Get-Content -LiteralPath $pinPath -Raw | ConvertFrom-Json
$pin.exe_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'deps/avrdude.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
$pin.conf_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'deps/avrdude.conf') -Algorithm SHA256).Hash.ToLowerInvariant()
$pin.modified_source_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'backend/usbasp.c') -Algorithm SHA256).Hash.ToLowerInvariant()
$pin.policy_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'backend/mat_usbasp_sck.h') -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText($pinPath, ($pin | ConvertTo-Json -Depth 5) + "`n", $utf8)
Write-Host 'Built local AVRDUDE 8.1-mat-sck2. Pins updated; rebuild and verify MAT BootTool next.'
