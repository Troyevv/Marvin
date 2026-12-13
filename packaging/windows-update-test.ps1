$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$lab = Join-Path $env:RUNNER_TEMP 'update-lab'
$proof = Join-Path $env:RUNNER_TEMP 'update-evidence'
$control = Join-Path $lab 'control'
New-Item -ItemType Directory $lab,$proof,$control | Out-Null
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
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $password
$credential = [pscredential]::new("$env:COMPUTERNAME\$user", $password)
$fixtures = $null
$child = $null
$activeTxn = $null
$local = $null
try {
    $sid = '*' + $account.SID.Value
    $checkout = (Get-Location).Path
    $pythonRoot = & $python -c 'import sys; print(sys.base_prefix)'
    icacls $lab /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' ("${sid}:(OI)(CI)RX") | Out-Null
    foreach ($directory in @($checkout, $pythonRoot)) {
        icacls $directory /grant ("${sid}:(OI)(CI)RX") | Out-Null
    }
    foreach ($directory in @($proof, $control)) {
        icacls $directory /grant ("${sid}:(OI)(CI)M") | Out-Null
    }
    if ($env:IPC_BENCHMARK -eq 'true') {
        $probe = Join-Path $lab 'ipc-probe'
        cmake -S packaging/ipc-qa -B $probe -A x64
        cmake --build $probe --config Release
        New-Item -ItemType File -Path (Join-Path $lab 'ipc-benchmark') | Out-Null
    }
    $offline = [scriptblock]::Create([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'update-offline.ps1')))
    $state = Join-Path $lab 'firewall-state'
    'off' | Set-Content -LiteralPath $state -Encoding ascii
    $fixtures = Start-Job -WorkingDirectory $checkout -ArgumentList "$PSScriptRoot/windows-update-fixtures.ps1" -ScriptBlock {
        param($fixtureScript)
        & $fixtureScript 2>&1
    }
    # Clean Setup and the historical donor need only the signed initial release.
    # The cycle waits for Stable before exposing it to the installed client.
    while (!(Test-Path -LiteralPath (Join-Path $lab 'v0.1.0-preview.31.ready'))) {
        if ($fixtures.State -in @('Completed', 'Failed', 'Stopped')) {
            Receive-Job $fixtures -ErrorAction Stop
            throw 'Fixture producer exited before the initial package was ready'
        }
        Start-Sleep -Milliseconds 500
    }
    # The installer, the interactive panel, HKCU and DPAPI all belong to the same
    # ordinary per-user installation. The signed fixture producer remains separate.
    if ($env:COPY_BENCHMARK -eq 'true') {
        New-Item -ItemType File -Path (Join-Path $lab 'copy-benchmark') | Out-Null
    }
    $script = Join-Path $lab 'cycle.ps1'
    @'
param($Python, $Packages, $Evidence, $ExpectedSid)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ($identity.User.Value -ne $ExpectedSid) { throw 'Unexpected installed QA owner' }
$hive = Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$ExpectedSid"
$env:USERPROFILE = [Environment]::ExpandEnvironmentVariables($hive.ProfileImagePath)
$profilePath = [IO.Path]::GetFullPath($env:USERPROFILE)
$env:LOCALAPPDATA = Join-Path $profilePath 'AppData\Local'
$env:APPDATA = Join-Path $profilePath 'AppData\Roaming'
# A fresh secondary logon need not have materialized the Start menu or
# roaming folders. The cycle checks the real local known folder in its new
# process and exercises the installed shortcut after Setup creates it.
[IO.Directory]::CreateDirectory($env:APPDATA) | Out-Null
$env:TEMP = $env:TMP = Join-Path $env:LOCALAPPDATA 'Temp'
[IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
$env:MARVIN_QA_RELEASES = $Packages
$env:MARVIN_QA_EVIDENCE = $Evidence
$env:MARVIN_QA_PREPARING_FIXTURES = '1'
$env:QT_QUICK_BACKEND = 'software'
$env:PYTHONUTF8 = '1'
& $Python -u packaging/update-cycle.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if (Test-Path -LiteralPath (Join-Path $Packages 'copy-benchmark')) {
    & $Python -u packaging/update-copy-benchmark.py
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
if (Test-Path -LiteralPath (Join-Path $Packages 'ipc-benchmark')) {
    & $Python -u packaging/ipc-qa/experiment.py
}
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script -Encoding utf8BOM
    Start-Service seclogon
    $shell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $out = Join-Path $lab 'cycle.log'
    $err = Join-Path $lab 'cycle-errors.log'
    $arguments = "-NoProfile -NonInteractive -File `"$script`" `"$python`" `"$lab`" `"$proof`" $($account.SID.Value)"
    $child = Start-Process $shell -Credential $credential -LoadUserProfile -WorkingDirectory $checkout -PassThru `
        -ArgumentList $arguments -RedirectStandardOutput $out -RedirectStandardError $err
    $marker = Join-Path $control 'firewall-transaction'
    $profileKey = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$($account.SID.Value)"
    while (!$child.WaitForExit(250)) {
        # Accept only an opaque transaction id. The disposable account cannot
        # select arbitrary program paths or rule groups for the privileged runner.
        try { $id = [IO.File]::ReadAllText($marker) } catch [IO.FileNotFoundException] { $id = '' }
        if ($id -and $id -cnotmatch '^[0-9a-f]{32}$') { throw 'Invalid QA transaction id' }
        if ($activeTxn -and $id -ne (Split-Path -Leaf $activeTxn)) {
            & $offline -Transaction $activeTxn -LocalAppData $local -Remove
            $activeTxn = $null
            'off' | Set-Content -LiteralPath $state -Encoding ascii
        }
        if ($id -and !$activeTxn) {
            $accountProfile = (Get-ItemProperty -LiteralPath $profileKey).ProfileImagePath
            $local = Join-Path ([Environment]::ExpandEnvironmentVariables($accountProfile)) 'AppData/Local'
            $activeTxn = Join-Path $local "Marvin/updates/$id"
            & $offline -Transaction $activeTxn -LocalAppData $local
            $id | Set-Content -LiteralPath $state -Encoding ascii
        }
    }
    $child.WaitForExit()
    Get-Content -LiteralPath $out,$err
    if ($child.ExitCode) { throw "Installed ordinary-user cycle exited with $($child.ExitCode)" }
    Wait-Job $fixtures | Out-Null
    Receive-Job $fixtures -ErrorAction Stop
    if ($fixtures.State -ne 'Completed') { throw "Fixture producer ended with $($fixtures.State)" }
    # Native QA processes have shut down. Staging files can now be removed,
    # including .pyd files that Windows locks while an installed client runs.
    $cleanup = [Diagnostics.Stopwatch]::StartNew()
    foreach ($n in 1..5) {
        Remove-Item -LiteralPath (Join-Path $lab "bundle-$n") -Recurse -Force
    }
    Write-Output "QA_CLEANUP bundles_ms=$($cleanup.ElapsedMilliseconds)"
    # Supplement the native desktop captures on hosted VMs with a 1024px monitor.
    $env:QT_QPA_PLATFORM = 'offscreen'
    & $python packaging/update-layout.py
} finally {
    if ($child -and !$child.HasExited) { $child.Kill($true) }
    if ($activeTxn) { & $offline -Transaction $activeTxn -LocalAppData $local -Remove }
    if ($fixtures) {
        Stop-Job $fixtures
        Remove-Job $fixtures
    }
    Remove-LocalUser -SID $account.SID
    Remove-Item Env:MARVIN_QA_PREPARING_FIXTURES
}
