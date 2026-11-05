[CmdletBinding()]
param(
 [string]$Compiler='gcc',
 [string]$Python='python'
)
$ErrorActionPreference='Stop'
$projectRoot=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$Compiler=(Get-Command $Compiler -CommandType Application -ErrorAction Stop).Source
$Python=(Get-Command $Python -CommandType Application -ErrorAction Stop).Source
Push-Location -LiteralPath $projectRoot
try {
 New-Item -ItemType Directory -Force -Path build | Out-Null
 & $Compiler -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -shared -static-libgcc -I native/include native/profile_bridge.c native/core/config.c native/core/firmware.c native/core/sha256.c native/core/ihex.c -o build/mat_profile.dll
 if($LASTEXITCODE){throw 'Profile DLL compilation failed'}
 & $Python -m unittest discover -s tests -v
 if($LASTEXITCODE){throw 'Tests failed'}
 $profileDll=Join-Path $projectRoot 'build/mat_profile.dll'
 & $Python -m PyInstaller --noconfirm --onefile --console --noupx --name MAT_AppFlasher_x64 --distpath build/windows --workpath build/pyinstaller --specpath build --add-binary "$profileDll;." main.py
 if($LASTEXITCODE){throw 'Windows packaging failed'}
 $appVersion=(& $Python -c 'from mat_flasher import __version__; print(__version__)').Trim()
 $receipt=[ordered]@{version=$appVersion;exe_sha256=(Get-FileHash -LiteralPath build/windows/MAT_AppFlasher_x64.exe -Algorithm SHA256).Hash.ToLowerInvariant();profile_dll_sha256=(Get-FileHash -LiteralPath build/mat_profile.dll -Algorithm SHA256).Hash.ToLowerInvariant();compiler=(& $Compiler --version | Select-Object -First 1);tests_passed=$true;physical_programming_tested=$false}
 $receipt | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath build/build-receipt.json -Encoding utf8
} finally {Pop-Location}
