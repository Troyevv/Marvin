# Disposable Windows runner only. Measure the installed binaries without the
# runner's elevated token. Keep MSI setup/removal in the parent test process.
param([Parameter(Mandatory)][string]$Python, [Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'This check requires a GitHub-hosted Windows runner'
}
$checkout = (Get-Location).Path
$work = Join-Path $env:RUNNER_TEMP ('monitor-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work, $OutputDirectory | Out-Null
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
try {
    $sid = '*' + $account.SID.Value
    foreach ($dir in @($checkout, (Split-Path -Parent $Python), $work, $OutputDirectory)) {
        $rights = if ($dir -eq $work -or $dir -eq $OutputDirectory) { 'M' } else { 'RX' }
        icacls $dir /grant ("${sid}:(OI)(CI)$rights") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot prepare the disposable monitor account' }
    }
    $script = Join-Path $work 'monitor.ps1'
    @'
param($Python, $OutputDirectory)
$env:PYTHONUTF8 = '1'
$env:QT_QPA_PLATFORM = 'windows'
$env:QT_QUICK_BACKEND = 'software'
$env:TEMP = $PSScriptRoot
$env:TMP = $PSScriptRoot
& $Python -I tests/installed_system_cost.py $OutputDirectory --ordinary *> (Join-Path $PSScriptRoot 'result.log')
exit $LASTEXITCODE
'@ | Set-Content $script -Encoding utf8BOM
    Start-Service seclogon
    $credential = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    $shell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $arguments = "-NoProfile -NonInteractive -File `"$script`" `"$Python`" `"$OutputDirectory`""
    $child = Start-Process $shell -Credential $credential -LoadUserProfile -WorkingDirectory $checkout -ArgumentList $arguments -PassThru
    if (!$child.WaitForExit(1200000)) {
        $child.Kill($true)
        throw 'Installed monitor test timed out'
    }
    Get-Content -LiteralPath (Join-Path $work 'result.log')
    if ($child.ExitCode) { throw "Ordinary monitor test failed with exit code $($child.ExitCode)" }
} finally {
    Remove-LocalUser -Name $user
}
