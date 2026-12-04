# CI only: exercise the packaged runtime on a disposable, non-administrator account.
param([Parameter(Mandatory)][string]$Python, [switch]$VolumeScan)
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('r31-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory $work | Out-Null
Copy-Item tests/test_system_diagnostics.py, tests/test_system_files.py, tests/test_system_lifecycle.py, tests/test_system_journal.py $work
$aliasRoot = Join-Path ([IO.Path]::GetPathRoot($env:SystemRoot)) ('marvin-r32-fixture-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory $aliasRoot | Out-Null
$pattern = 'test_system*.py'
$waitMs = 300000
if ($VolumeScan) {
    Copy-Item tests/system_volume_acceptance.py $work
    $pattern = 'system_volume_acceptance.py'
    $waitMs = 7200000
}
$log = Join-Path $work 'native.log'
$script = Join-Path $work 'smoke.ps1'
@"
`$env:MARVIN_TEST_LIFECYCLE = '1'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
`$env:PYTHONUTF8 = '1'
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:MARVIN_SHORTNAME_FIXTURE_PARENT = '$aliasRoot'
& '$Python' -I -m unittest discover -s '$work' -p '$pattern' -v *> '$log'
exit `$LASTEXITCODE
"@ | Set-Content $script -Encoding utf8BOM
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
try {
    $sid = '*' + $account.SID.Value
    icacls (Split-Path -Parent $Python) /grant ("${sid}:(OI)(CI)RX") | Out-Null
    if ($LASTEXITCODE) { throw 'Package ACL failed' }
    icacls $aliasRoot /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Fixture ACL failed' }
    icacls $work /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Test output ACL failed' }
    Start-Service seclogon
    $creds = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $creds -LoadUserProfile -WorkingDirectory $work -ArgumentList "-NoProfile -NonInteractive -File `"$script`"" -PassThru
    if (!$child.WaitForExit($waitMs)) { $child.Kill(); throw 'Native acceptance timeout' }
    if (Test-Path $log) { Get-Content $log }
    if ($child.ExitCode -ne 0) { throw 'Standard-token smoke failed' }
} finally {
    Remove-LocalUser -Name $user
    Remove-Item -LiteralPath $aliasRoot -Recurse -Force
}
