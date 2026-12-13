# Disposable Windows runner only. Measure the installed binaries without the
# runner's elevated token. Keep MSI setup/removal in the parent test process.
param([Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'This check requires a GitHub-hosted Windows runner'
}
$checkout = (Get-Location).Path
$work = Join-Path $env:RUNNER_TEMP ('monitor-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work, $OutputDirectory | Out-Null
# The runner's per-user install lives under a different user's private profile.
# Stage the complete tree produced by native Setup, without the runner's profile,
# settings, inherited permissions or a second installer process.
$current = Join-Path $env:LOCALAPPDATA 'MarvinApp\current'
Copy-Item -LiteralPath $current -Destination (Join-Path $work 'current') -Recurse -Force
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
try {
    $sid = '*' + $account.SID.Value
    foreach ($dir in @($checkout, $work, $OutputDirectory)) {
        $rights = if ($dir -eq $work -or $dir -eq $OutputDirectory) { 'M' } else { 'RX' }
        icacls $dir /grant ("${sid}:(OI)(CI)$rights") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot prepare the disposable monitor account' }
    }
    $script = Join-Path $work 'monitor.ps1'
    @'
param($OutputDirectory)
$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'result.log'
trap { $_.Exception.Message | Add-Content -LiteralPath $log; exit 1 }
'Preparing the ordinary user installation' | Set-Content -LiteralPath $log
$env:LOCALAPPDATA = [Environment]::GetFolderPath('LocalApplicationData')
$env:USERPROFILE = [Environment]::GetFolderPath('UserProfile')
$env:APPDATA = [Environment]::GetFolderPath('ApplicationData')
$env:PYTHONUTF8 = '1'
$env:QT_QPA_PLATFORM = 'windows'
$env:QT_QUICK_BACKEND = 'software'
$env:TEMP = $PSScriptRoot
$env:TMP = $PSScriptRoot
$Python = Join-Path $env:LOCALAPPDATA 'MarvinApp\current\python\python.exe'
if (Test-Path -LiteralPath $Python) { throw 'Expected a fresh user profile' }
$root = Join-Path $env:LOCALAPPDATA 'MarvinApp'
New-Item -ItemType Directory $root | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'current') -Destination $root -Recurse -Force
if (!(Test-Path -LiteralPath $Python)) { throw 'Missing installed Python' }
'Starting installed runtime and panel' | Add-Content -LiteralPath $log
$ErrorActionPreference = 'Continue'
& $Python -I tests/installed_system_cost.py $OutputDirectory --ordinary *>> $log
exit $LASTEXITCODE
'@ | Set-Content $script -Encoding utf8BOM
    Start-Service seclogon
    $credential = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    $shell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $arguments = "-NoProfile -NonInteractive -File `"$script`" `"$OutputDirectory`""
    $child = Start-Process $shell -Credential $credential -LoadUserProfile -WorkingDirectory $checkout -ArgumentList $arguments -PassThru
    if (!$child.WaitForExit(1200000)) {
        $child.Kill($true)
        throw 'Installed monitor test timed out'
    }
    $log = Join-Path $work 'result.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
    if ($child.ExitCode -ne 0) { throw "Ordinary monitor test failed with exit code $($child.ExitCode)" }
} finally {
    Remove-LocalUser -Name $user
}
