[CmdletBinding()]
param(
    [string]$Compiler = 'x86_64-w64-mingw32-gcc',
    [string]$Windres = 'x86_64-w64-mingw32-windres',
    [string]$Objdump = 'x86_64-w64-mingw32-objdump',
    [string]$OutputDirectory = 'build/windows'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$payloadExe = Join-Path $projectRoot 'deps/avrdude.exe'
$payloadConf = Join-Path $projectRoot 'deps/avrdude.conf'
$lockPath = Join-Path $projectRoot 'win/backend.lock.json'

# No downloads, automatic pin creation, tool installation, hardware access or fallback.
foreach ($required in @($payloadExe, $payloadConf, $lockPath)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Missing reviewed build input: $required. This source package does not contain a ready Windows EXE."
    }
}
$pin = Get-Content -LiteralPath $lockPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($pin.version -ne '8.1-mat-sck2') { throw 'This build recipe is scoped to the reviewed AVRDUDE 8.1-mat-sck2 payload.' }
foreach ($hash in @($pin.exe_sha256, $pin.conf_sha256)) {
    if ($hash -notmatch '^[0-9a-fA-F]{64}$') {
        throw 'Backend SHA-256 pins are absent or invalid. Independently review the official release, then update backend.lock.json.'
    }
}
if ((Get-FileHash -LiteralPath $payloadExe -Algorithm SHA256).Hash -ine $pin.exe_sha256) { throw 'AVRDUDE EXE SHA-256 mismatch.' }
if ((Get-FileHash -LiteralPath $payloadConf -Algorithm SHA256).Hash -ine $pin.conf_sha256) { throw 'AVRDUDE configuration SHA-256 mismatch.' }
foreach ($tool in @($Compiler, $Windres, $Objdump)) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "Required compiler tool not installed: $tool" }
}
$target = & $Compiler '-dumpmachine'
if ($LASTEXITCODE -ne 0 -or $target -notmatch '^x86_64-w64-mingw32') { throw 'A Windows x64 MinGW-w64 compiler is required.' }

function Assert-SystemImports([string]$Binary) {
    $headers = & $Objdump '-p' $Binary 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect PE imports: $Binary" }
    $allowed = @('kernel32.dll', 'msvcrt.dll', 'ucrtbase.dll', 'advapi32.dll', 'user32.dll',
        'gdi32.dll', 'comdlg32.dll', 'shell32.dll', 'ole32.dll', 'oleaut32.dll', 'uuid.dll',
        'setupapi.dll', 'cfgmgr32.dll', 'winusb.dll', 'ws2_32.dll', 'bcrypt.dll', 'crypt32.dll',
        'secur32.dll', 'shlwapi.dll', 'version.dll', 'hid.dll', 'ntdll.dll', 'rpcrt4.dll', 'comctl32.dll')
    $found = @()
    foreach ($line in $headers) {
        if ($line -match 'DLL Name:\s*(\S+)') {
            $dll = $Matches[1].ToLowerInvariant()
            if (($allowed -notcontains $dll) -and ($dll -notmatch '^api-ms-win-(core|crt)-[a-z0-9-]+\.dll$')) {
                throw "Non-system or unreviewed dependency $dll in $Binary. Do not claim a standalone build; review/bundle dependencies explicitly."
            }
            $found += $dll
        }
    }
    if (-not $found.Count) { throw "No PE imports found: $Binary" }
    return $found
}

$discoveryPin = Get-Content -LiteralPath (Join-Path $projectRoot 'win/discovery.lock.json') -Raw | ConvertFrom-Json
foreach ($entry in $discoveryPin.PSObject.Properties) {
    if ((Get-FileHash -LiteralPath (Join-Path $projectRoot $entry.Name) -Algorithm SHA256).Hash -ine $entry.Value) { throw "Discovery libusb input pin mismatch: $($entry.Name)" }
}
$backendImports = Assert-SystemImports $payloadExe
$buildDirectory = if ([IO.Path]::IsPathRooted($OutputDirectory)) {
    [IO.Path]::GetFullPath($OutputDirectory)
} else { [IO.Path]::GetFullPath((Join-Path $projectRoot $OutputDirectory)) }
$generatedDirectory = Join-Path $buildDirectory 'generated'
New-Item -ItemType Directory -Force -Path $generatedDirectory | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)
$manifest = @"
#ifndef MAT_BACKEND_MANIFEST_H
#define MAT_BACKEND_MANIFEST_H
#define MAT_BACKEND_VERSION "8.1-mat-sck2"
#define MAT_BACKEND_EXE_SHA256 "$($pin.exe_sha256.ToLowerInvariant())"
#define MAT_BACKEND_CONF_SHA256 "$($pin.conf_sha256.ToLowerInvariant())"
#endif
"@
[IO.File]::WriteAllText((Join-Path $generatedDirectory 'backend_manifest.h'), $manifest, $utf8)
function Rc-Path([string]$Value) {
    # Resource compiler paths use forward slashes. Quotes in the checkout path are unsupported.
    if ($Value.Contains('"')) { throw 'Resource paths containing a double quote are unsupported.' }
    return $Value.Replace('\', '/')
}
$paths = @"
#define MAT_BACKEND_EXE_PATH "$(Rc-Path $payloadExe)"
#define MAT_BACKEND_CONF_PATH "$(Rc-Path $payloadConf)"
#define MAT_APPLICATION_MANIFEST_PATH "$(Rc-Path (Join-Path $projectRoot 'win/app.manifest'))"
"@
[IO.File]::WriteAllText((Join-Path $generatedDirectory 'payload_paths.h'), $paths, $utf8)
$resourceObject = Join-Path $buildDirectory 'resources.o'
& $Windres '-I' $generatedDirectory '-i' (Join-Path $projectRoot 'win/resource.rc') '-o' $resourceObject
if ($LASTEXITCODE -ne 0) { throw 'Resource compilation failed.' }

$sourceNames = @('src/config.c', 'src/firmware.c', 'src/sha256.c', 'src/ihex.c',
    'src/identity.c', 'src/identity_win.c', 'win/file_io.c', 'win/quote.c', 'win/backend.c', 'win/discovery.c', 'win/serial_discovery.c', 'win/programmer_picker.c', 'win/entry.c', 'win/gui.c')
$sources = @()
foreach ($name in $sourceNames) {
    $path = Join-Path $projectRoot $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing source: $name" }
    $sources += $path
}
$exe = Join-Path $buildDirectory 'MAT_BootTool_x64.exe'
$arguments = @('-std=c11', '-O2', '-Wall', '-Wextra', '-Wpedantic', '-Werror',
    '-D_WIN32_WINNT=0x0601', '-DUNICODE', '-D_UNICODE', '-municode',
    '-finput-charset=UTF-8', '-fexec-charset=UTF-8', '-static', '-static-libgcc',
    '-Wl,--subsystem,console', '-Wl,--nxcompat,--dynamicbase,--high-entropy-va,--no-insert-timestamp',
    '-I', (Join-Path $projectRoot 'include'), '-I', (Join-Path $projectRoot 'src'), '-I', $generatedDirectory)
$arguments += $sources
$arguments += @($resourceObject, (Join-Path $projectRoot 'backend/libusb/libusb-1.0.a'), '-lcomctl32', '-lcfgmgr32', '-lsetupapi', '-lshell32', '-lole32', '-luuid', '-ladvapi32',
    '-lcomdlg32', '-lgdi32', '-luser32', '-o', $exe)
& $Compiler @arguments
if ($LASTEXITCODE -ne 0) { throw 'Windows compilation failed. No successful build is claimed.' }
$appImports = Assert-SystemImports $exe
$compilerVersion = (& $Compiler '--version' | Select-Object -First 1)
$versionMatch=[regex]::Match([IO.File]::ReadAllText((Join-Path $projectRoot 'include/mat_boottool.h')), '#define MAT_TOOL_VERSION "([^"]+)"')
if(!$versionMatch.Success){throw 'Missing MAT_TOOL_VERSION'}
$receipt = [ordered]@{
    status = 'compiled_not_hardware_tested'; tool = 'MAT BootTool'; version = $versionMatch.Groups[1].Value;
    exe_sha256 = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant();
    backend_version = '8.1-mat-sck2'; backend_exe_sha256 = $pin.exe_sha256; backend_conf_sha256 = $pin.conf_sha256;
    compiler = $compilerVersion; backend_imports = @($backendImports); application_imports = @($appImports);
    physical_programming_tested = $false; windows_gui_runtime_tested = $false;
    windows_cli_runtime_tested = $false; authenticode_signed = $false
}
[IO.File]::WriteAllText((Join-Path $buildDirectory 'build-receipt.json'), ($receipt | ConvertTo-Json -Depth 4), $utf8)
Write-Host "Compiled: $exe"
Write-Host 'Compilation is not Windows GUI/CLI or physical programmer validation. Complete docs/windows-build.txt before release.'
