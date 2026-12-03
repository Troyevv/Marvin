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
$script = Join-Path $dir 'check.ps1'
Set-Content -LiteralPath $script -Value $commands -Encoding utf8BOM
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
    $credential = [pscredential]::new("$env:COMPUTERNAME\$user", (ConvertTo-SecureString $password -AsPlainText -Force))
    Start-Service seclogon
    $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $credential -LoadUserProfile -WorkingDirectory $dir -ArgumentList "-NoProfile -NonInteractive -File `"$script`"" -PassThru
    if (!$child.WaitForExit(120000)) {
        $child.Kill()
        throw 'Standard-user test process timed out'
    }
    if (Test-Path $log) { Get-Content $log }
    if (!(Test-Path $status)) { throw "Standard-user test process exited with $($child.ExitCode)" }
    if ((Get-Content $status) -ne '0') { throw 'Standard-token protocol regression failed' }
} finally {
    Remove-LocalUser -Name $user -ErrorAction SilentlyContinue
}
