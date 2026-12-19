# Produces a relocatable x64 directory using the same CPython and wheels as the tests.
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$root = Join-Path $env:RUNNER_TEMP 'Marvin-R1.8'
$revision = git rev-parse HEAD
$version = uv run --no-project --python 3.12 python -c "import tomllib; print('v'+tomllib.load(open('pyproject.toml', 'rb'))['project']['version']+'-acceptance.0')"
& "$PSScriptRoot/windows-bundle.ps1" -Destination $root -Version $version -Revision $revision
$python = Join-Path $root 'python/python.exe'
@'
@echo off
setlocal
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
"%~dp0python\python.exe" -I -m marvin --dev %*
if errorlevel 1 pause
'@ | Set-Content (Join-Path $root 'Marvin.cmd') -Encoding ascii
$recorder = Join-Path $root 'recording'
New-Item -ItemType Directory -Path $recorder
Copy-Item 'tests/windows_frame_evidence.py','tests/frame_target.py' $recorder
uv pip install --python $python --target "$recorder/recorder_lib" --no-deps pillow==13.0.0 imageio-ffmpeg==0.8.2 pywinauto==0.6.9 comtypes==1.5.0 six==1.17.0
@'
@echo off
setlocal
echo This records the Windows desktop while Marvin tests its window controls.
echo Close private windows first. Videos and measurements stay in the recordings folder.
pause
"%~dp0python\python.exe" -I "%~dp0recording\windows_frame_evidence.py" "%~dp0recordings"
pause
'@ | Set-Content (Join-Path $root 'Record-window.cmd') -Encoding ascii
# Verify from a different location, with the source checkout absent from sys.path.
$stage = Join-Path $env:RUNNER_TEMP 'Приёмка Marvin x64'
Move-Item $root $stage
Push-Location $stage
try {
    $env:QT_QPA_PLATFORM = 'offscreen'
    & .\python\python.exe -I -c "import marvin.runtime, win32crypt, socksio, winrt.windows.graphics.capture, winrt.windows.media.control, winrt.windows.storage.streams, marvin.media.service; from marvin.core.catalog import CATALOG; assert set(CATALOG.modules) == {'core','system','desktop','edgpt','dot','codex','media','steam','gaming'}; from marvin.gaming.profiles import BUNDLED, Profile; assert Profile.model_validate_json(BUNDLED.read_bytes()).game_id == 'x4'; from marvin.core.component import PACKAGE; assert PACKAGE.is_file()"
    & "$PSScriptRoot/../ci/analysis-test-account.ps1" -Python "$stage/python/python.exe" `
        -Arguments @('-I',"$PSScriptRoot/acceptance-start.py")
    tar.exe -a -cf "$env:RUNNER_TEMP/Marvin-R1.8-Windows-x64.zip" .
} finally { Pop-Location }
