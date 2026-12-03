# Produces a relocatable x64 directory using the same CPython and wheels as the tests.
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$root = Join-Path $env:RUNNER_TEMP 'Marvin-R1.8'
$runtime = Join-Path $root 'python'
$install = Join-Path $env:RUNNER_TEMP 'marvin-cpython'
uv python install 3.12.14 --install-dir $install
$source = Get-ChildItem $install -Directory -Filter 'cpython-3.12.14-windows-x86_64-none' | Select-Object -First 1
if (!$source) { throw 'CPython x64 was not installed' }
New-Item -ItemType Directory -Path $root
Copy-Item $source.FullName $runtime -Recurse
$python = Join-Path $runtime 'python.exe'
$requirements = Join-Path $env:RUNNER_TEMP 'marvin-requirements.txt'
uv export --locked --no-dev --no-emit-project -o $requirements
uv pip install --python $python --break-system-packages --require-hashes -r $requirements
uv build --wheel --out-dir "$env:RUNNER_TEMP/marvin-wheel"
$wheel = (Get-ChildItem "$env:RUNNER_TEMP/marvin-wheel" -Filter '*.whl').FullName
uv pip install --python $python --break-system-packages --no-deps $wheel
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
Copy-Item 'tests/windows_frame_evidence.py' $recorder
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
git rev-parse HEAD | Set-Content (Join-Path $root 'REVISION.txt') -Encoding ascii
# Verify from a different location, with the source checkout absent from sys.path.
$stage = Join-Path $env:RUNNER_TEMP 'Приёмка Marvin x64'
Move-Item $root $stage
Push-Location $stage
try {
    $env:QT_QPA_PLATFORM = 'offscreen'
    & .\python\python.exe -I -c "import marvin.runtime, win32crypt, socksio, winrt.windows.graphics.capture; from marvin.core.catalog import CATALOG; assert set(CATALOG.modules) == {'core','system','desktop','edgpt','dot','codex'}; from marvin.core.component import PACKAGE; assert PACKAGE.is_file()"
    $profile = Join-Path $env:RUNNER_TEMP 'acceptance-smoke'
    $proc = Start-Process '.\python\python.exe' -ArgumentList "-I -m marvin --profile `"$profile`" --port 18765 --headless" -PassThru
    try {
        for ($i=0; $i -lt 75 -and !(Test-Path "$profile/instance.json"); $i++) {
            if ($proc.HasExited) { throw "Runtime exited: $($proc.ExitCode)" }
            Start-Sleep -Milliseconds 400
        }
        & .\python\python.exe -I -m marvin --profile $profile --status
        & .\python\python.exe -I -m marvin --profile $profile --stop
        if (!$proc.WaitForExit(15000) -or $proc.ExitCode -ne 0) { throw 'Shutdown failed' }
    } finally {
        if (!$proc.HasExited) { Stop-Process -Id $proc.Id }
    }
    tar.exe -a -cf "$env:RUNNER_TEMP/Marvin-R1.8-Windows-x64.zip" .
} finally { Pop-Location }
