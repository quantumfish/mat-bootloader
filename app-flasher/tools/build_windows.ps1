[CmdletBinding()]
param(
 [string]$Compiler='gcc',
 [string]$Python='python',
 [switch]$VerifyOnly,
 [string]$DistDir='build/windows'
)
$ErrorActionPreference='Stop'
$projectRoot=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$Compiler=(Get-Command $Compiler -CommandType Application -ErrorAction Stop).Source
$Python=(Get-Command $Python -CommandType Application -ErrorAction Stop).Source
Push-Location -LiteralPath $projectRoot
try {
 New-Item -ItemType Directory -Force -Path build | Out-Null
 # Keep the standalone source bundle in sync with the canonical BootTool core.
 # When building the full repository, always compile the current matching core.
 $boottoolRoot=Join-Path $projectRoot '../boottool'
 if(Test-Path -LiteralPath (Join-Path $boottoolRoot 'include/mat_boottool.h')) {
  Copy-Item -LiteralPath (Join-Path $boottoolRoot 'include/mat_boottool.h') -Destination native/include/mat_boottool.h
  foreach($coreName in @('config.c','firmware.c','sha256.c','ihex.c','templates.h','templates_m16.h','templates_modern.h','templates_no_de.h')) {
   Copy-Item -LiteralPath (Join-Path $boottoolRoot "src/$coreName") -Destination (Join-Path 'native/core' $coreName)
  }
 }
 & $Compiler -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -shared -static-libgcc -I native/include native/profile_bridge.c native/core/config.c native/core/firmware.c native/core/sha256.c native/core/ihex.c -o build/mat_profile.dll
 if($LASTEXITCODE){throw 'Profile DLL compilation failed'}
 # Recreate all current-image fixtures with the same core as the packaged DLL.
 # Historical wdton_0_6_, metadata and sparse fixtures are never overwritten.
 foreach($fixtureName in @('make_m8_fixtures','make_m16_fixtures','make_modern_fixtures','make_no_de_fixtures','make_nano_fixtures')) {
  & $Compiler -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -I native/include "tools/$fixtureName.c" native/core/config.c native/core/firmware.c native/core/sha256.c native/core/ihex.c -o "build/$fixtureName.exe"
  if($LASTEXITCODE){throw "Fixture builder compilation failed: $fixtureName"}
  & "./build/$fixtureName.exe"
  if($LASTEXITCODE){throw "Fixture generation failed: $fixtureName"}
 }
 & $Compiler -std=c11 -O2 -Wall -Wextra -Wpedantic -Werror -I native/include tools/make_clock_fixtures.c native/core/config.c native/core/firmware.c native/core/sha256.c native/core/ihex.c -o build/make_clock_fixtures.exe
 if($LASTEXITCODE){throw 'Clock fixture builder compilation failed'}
 New-Item -ItemType Directory -Force -Path build/clock-fixtures | Out-Null
 & ./build/make_clock_fixtures.exe build/clock-fixtures
 if($LASTEXITCODE){throw 'Clock profile fixture generation failed'}
 & $Python tools/verify_release.py
 if($LASTEXITCODE){throw 'Tests failed'}
 if($VerifyOnly){return}
 $profileDll=Join-Path $projectRoot 'build/mat_profile.dll'
 & $Python -m PyInstaller --noconfirm --onefile --console --noupx --name MAT_AppFlasher_x64 --distpath $DistDir --workpath build/pyinstaller --specpath build --add-binary "$profileDll;." main.py
 if($LASTEXITCODE){throw 'Windows packaging failed'}
 & $Python -m PyInstaller --noconfirm --onefile --console --noupx --name MAT_Guard24_avrdude_x64 --distpath $DistDir --workpath build/pyinstaller-avrdude --specpath build --add-binary "$profileDll;." guard24_avrdude.py
 if($LASTEXITCODE){throw 'Guard24 console packaging failed'}
 & $Python -m PyInstaller --noconfirm --onefile --console --noupx --name MAT_AppFlasher_CLI_x64 --distpath $DistDir --workpath build/pyinstaller-cli --specpath build --add-binary "$profileDll;." app_flasher_cli.py
 if($LASTEXITCODE){throw 'App Flasher console packaging failed'}
 $appVersion=(& $Python -c 'from mat_flasher import __version__; print(__version__)').Trim()
 $validation=Get-Content -LiteralPath build/release-validation.json -Raw | ConvertFrom-Json
 $receipt=[ordered]@{
  version=$appVersion
  executable_directory=[IO.Path]::GetFullPath((Join-Path $projectRoot $DistDir))
  exe_sha256=(Get-FileHash -LiteralPath (Join-Path $DistDir 'MAT_AppFlasher_x64.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
  guard24_console_sha256=(Get-FileHash -LiteralPath (Join-Path $DistDir 'MAT_Guard24_avrdude_x64.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
  app_console_sha256=(Get-FileHash -LiteralPath (Join-Path $DistDir 'MAT_AppFlasher_CLI_x64.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
  profile_dll_sha256=(Get-FileHash -LiteralPath build/mat_profile.dll -Algorithm SHA256).Hash.ToLowerInvariant()
  compiler=(& $Compiler --version | Select-Object -First 1)
  tests_passed=($validation.status -eq 'PASS')
  tests_run=$validation.tests_run
  clock_profile_cases=$validation.generated_clock_profile_cases
  validation_sha256=(Get-FileHash -LiteralPath build/release-validation.json -Algorithm SHA256).Hash.ToLowerInvariant()
  physical_programming_tested=$false
 }
 $receipt | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath build/build-receipt.json -Encoding utf8
} finally {Pop-Location}
