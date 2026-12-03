# CI only: exercise the packaged runtime on a disposable, non-administrator account.
param([Parameter(Mandatory)][string]$Python)
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('r31-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory $work | Out-Null
Copy-Item tests/test_system_diagnostics.py, tests/test_system_files.py $work
$log = Join-Path $work 'native.log'
$script = Join-Path $work 'smoke.ps1'
@"
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
`$env:PYTHONUTF8 = '1'
`$env:TEMP = '$work'
`$env:TMP = '$work'
& '$Python' -I -m unittest discover -s '$work' -p test_system*.py -v *> '$log'
exit `$LASTEXITCODE
"@ | Set-Content $script -Encoding utf8BOM
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
try {
    $sid = '*' + $account.SID.Value
    icacls (Split-Path -Parent $Python) /grant ("${sid}:(OI)(CI)RX") | Out-Null
    if ($LASTEXITCODE) { throw 'Package ACL failed' }
    icacls $work /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Test output ACL failed' }
    Start-Service seclogon
    $creds = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $creds -LoadUserProfile -WorkingDirectory $work -ArgumentList "-NoProfile -NonInteractive -File `"$script`"" -PassThru
    if (!$child.WaitForExit(300000)) { $child.Kill(); throw 'Native acceptance timeout' }
    if (Test-Path $log) { Get-Content $log }
    if ($child.ExitCode -ne 0) { throw 'Standard-token smoke failed' }
} finally { Remove-LocalUser -Name $user }
