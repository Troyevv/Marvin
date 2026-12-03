# CI only. Run the real App Server as the runner's standard user, even when
# the enclosing Actions service is elevated. No UAC prompt or sandbox setup.
$ErrorActionPreference = 'Stop'
$name = 'Marvin-Codex-' + [guid]::NewGuid().ToString('N')
$dir = Join-Path $env:RUNNER_TEMP $name
New-Item -ItemType Directory -Path $dir | Out-Null
$log = Join-Path $dir 'result.log'
$status = Join-Path $dir 'exit.txt'
$root = (Get-Location).Path.Replace("'", "''")
$native = $env:MARVIN_TEST_CODEX_RELEASE.Replace("'", "''")
$commands = @"
Set-Location -LiteralPath '$root'
`$env:MARVIN_TEST_CODEX_RELEASE = '$native'
`$env:MARVIN_REQUIRE_STANDARD_CODEX = '1'
`$env:TEMP = '$dir'
`$env:TMP = '$dir'
`$env:PYTHONUTF8 = '1'
& '.\.venv\Scripts\python.exe' -m unittest discover -s tests -p test_codex.py -k OfficialProtocol -v *> '$log'
[IO.File]::WriteAllText('$status', [string]`$LASTEXITCODE)
"@
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($commands))
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -EncodedCommand $encoded"
# Hosted runners can keep an administrator token even at RunLevel Limited.
# A disposable local standard account exercises the same non-admin check as a desktop user.
$user = "mrv" + [guid]::NewGuid().ToString('N').Substring(0,12)
$password = [guid]::NewGuid().ToString('N') + 'aA1!'
$account = New-LocalUser -Name $user -Password (ConvertTo-SecureString $password -AsPlainText -Force)
try {
    $trustee = '*' + $account.SID.Value
    $pythonRoot = & '.\.venv\Scripts\python.exe' -c "import sys; print(sys.base_prefix)"
    $cliDir = Split-Path -Parent $env:MARVIN_TEST_CODEX_RELEASE
    foreach ($path in @($root, $pythonRoot, $cliDir)) {
        & icacls $path /grant ("${trustee}:(OI)(CI)RX") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot grant read access to test files' }
    }
    & icacls $dir /grant ("${trustee}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot prepare test output directory' }
    Register-ScheduledTask -TaskName $name -Action $action -User "$env:COMPUTERNAME\$user" -Password $password -RunLevel Limited | Out-Null
    Start-ScheduledTask -TaskName $name
    $deadline = (Get-Date).AddMinutes(2)
    while (!(Test-Path $status) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    if (Test-Path $log) { Get-Content $log }
    if (!(Test-Path $status)) {
        $result = (Get-ScheduledTaskInfo -TaskName $name).LastTaskResult
        throw "Standard-token process did not finish (scheduler $result)"
    }
    if ((Get-Content $status) -ne '0') { throw 'Standard-token protocol regression failed' }
} finally {
    Remove-LocalUser -Name $user -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
}
