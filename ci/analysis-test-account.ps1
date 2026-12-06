# Run exactly the selected integration cases under a separate ordinary Windows account.
param([Parameter(Mandatory)][string]$Python, [Parameter(Mandatory)][string]$Suite,
      [Parameter(Mandatory)][string]$Selection)
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('analysis-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $password
try {
    $sid = '*' + $account.SID.Value
    $runtime = & $Python -c 'import sys;print(sys.base_prefix)'
    if ($LASTEXITCODE) { throw 'Cannot locate the selected Python runtime' }
    $checkout = (Get-Location).Path
    foreach ($directory in @($checkout, $runtime, (Split-Path -Parent $Suite)) | Sort-Object -Unique) {
        icacls $directory /grant ("${sid}:(OI)(CI)RX") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot open the test checkout under the ordinary account' }
    }
    icacls $work /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot prepare the test account workspace' }
    Copy-Item -LiteralPath $Selection -Destination (Join-Path $work 'cases.txt')
    $script = Join-Path $work 'run.ps1'
    # Arguments and the UTF-8 test list are data. This script runs in that user's fresh profile.
    @'
param($Python, $Suite)
$env:TEMP = $PSScriptRoot
$env:TMP = $PSScriptRoot
$env:PYTHONUTF8 = '1'
$env:QT_QPA_PLATFORM = 'offscreen'
& $Python $Suite selected-analysis (Join-Path $PSScriptRoot 'cases.txt') *> (Join-Path $PSScriptRoot 'result.log')
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script -Encoding utf8BOM
    Start-Service seclogon
    $credential = [pscredential]::new("$env:COMPUTERNAME\$user", $password)
    $shell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $child = Start-Process $shell -Credential $credential -LoadUserProfile -WorkingDirectory $checkout -PassThru -ArgumentList "-NoProfile -NonInteractive -File `"$script`" `"$Python`" `"$Suite`""
    if (!$child.WaitForExit(600000)) {
        $child.Kill($true)
        throw 'Ordinary file analysis cases timed out'
    }
    $log = Join-Path $work 'result.log'
    if (!(Test-Path -LiteralPath $log)) { throw 'The ordinary account did not start the selected tests' }
    Get-Content -LiteralPath $log
    if ($child.ExitCode) { throw "Ordinary file analysis tests exited with code $($child.ExitCode)" }
} finally {
    Remove-LocalUser -Name $user -ErrorAction SilentlyContinue
}
