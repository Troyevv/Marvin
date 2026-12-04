$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$lab = Join-Path $env:RUNNER_TEMP 'update-lab'
$proof = Join-Path $env:RUNNER_TEMP 'update-evidence'
New-Item -Type Directory $lab,$proof | Out-Null
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$env:MARVIN_QA_RELEASES = $lab
$env:MARVIN_QA_EVIDENCE = $proof
$env:QT_QUICK_BACKEND = 'software'
$env:PYTHONUTF8 = '1'
# The separate process owns its disposable private key. The installed runtime
# sees a release only after its packages, signed history and manifest are ready.
$env:MARVIN_QA_PREPARING_FIXTURES = '1'
# Capture native tools' progress inside the producer. Receive-Job otherwise
# replays ordinary stderr as a terminating error even when the tool exited 0.
$fixtures = Start-Job -WorkingDirectory (Get-Location).Path -ArgumentList "$PSScriptRoot/windows-update-fixtures.ps1" -ScriptBlock {
    param($fixtureScript)
    & $fixtureScript 2>&1
}
try {
    while (!(Test-Path -LiteralPath (Join-Path $lab 'v0.1.0.ready'))) {
        if ($fixtures.State -in @('Completed', 'Failed', 'Stopped')) {
            Receive-Job $fixtures -ErrorAction Stop
            throw 'Fixture producer exited before the initial and stable packages were ready'
        }
        Start-Sleep -Milliseconds 500
    }
    & $python packaging/update-cycle.py
    Wait-Job $fixtures | Out-Null
    Receive-Job $fixtures -ErrorAction Stop
    if ($fixtures.State -ne 'Completed') { throw "Fixture producer ended with $($fixtures.State)" }
    # Native QA processes have shut down. Staging files can now be removed,
    # including .pyd files that Windows locks while an installed client runs.
    foreach ($n in 1..5) {
        Remove-Item -LiteralPath (Join-Path $lab "bundle-$n") -Recurse -Force
    }
    # Supplement the native desktop captures on hosted VMs with a 1024px monitor.
    $env:QT_QPA_PLATFORM = 'offscreen'
    & $python packaging/update-layout.py
} finally {
    Stop-Job $fixtures
    Remove-Job $fixtures
    Remove-Item Env:MARVIN_QA_PREPARING_FIXTURES
}
