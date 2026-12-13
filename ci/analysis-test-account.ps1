# Disposable hosted Windows runners only. The product never selects a test token.
param([Parameter(Mandatory)][string]$Python, [string]$Suite, [string]$Selection,
      [string[]]$Arguments, [string[]]$Writable, [hashtable]$Environment = @{}, [switch]$Split)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_ACTIONS -ne 'true') { throw 'Hosted Windows CI only' }
$work = Join-Path $env:RUNNER_TEMP ('analysis-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $password
try {
    if ($Split) { Add-LocalGroupMember -SID S-1-5-32-544 -Member $account }
    $sid = '*' + $account.SID.Value
    $Environment = $Environment.Clone()
    $runtime = & $Python -X utf8 -c 'import sys;print(sys.base_prefix)'
    if ($LASTEXITCODE) { throw 'Cannot locate the selected Python runtime' }
    $checkout = (Get-Location).Path
    $venv = & $Python -X utf8 -c 'import sys;print(sys.prefix)'
    $read = @($checkout, $runtime, $venv)
    if ($Suite) { $read += Split-Path -Parent $Suite }
    if ($env:MARVIN_TEST_TUNNEL_CLIENT) { $read += Split-Path -Parent $env:MARVIN_TEST_TUNNEL_CLIENT }
    foreach ($directory in $read | Sort-Object -Unique) {
        icacls $directory /grant ("${sid}:(OI)(CI)RX") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot open the test checkout under the ordinary account' }
    }
    icacls $work /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot prepare the test account workspace' }
    if ($env:MARVIN_TEST_CAPTURE_CONNECTION) { $Writable += @($env:MARVIN_TEST_CAPTURE_CONNECTION) }
    foreach ($directory in $Writable) {
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
        icacls $directory /grant ("${sid}:(OI)(CI)M") | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot prepare test output' }
    }
    if ($Selection) {
        Copy-Item -LiteralPath $Selection -Destination (Join-Path $work 'cases.txt')
        $Arguments = @($Suite, 'selected-analysis', (Join-Path $work 'cases.txt'))
    }
    foreach ($key in 'PATH','GITHUB_ACTIONS','RUNNER_ENVIRONMENT','MARVIN_TEST_MACHINE_MARKER','MARVIN_NO_PAUSE',
            'MARVIN_TEST_CAPTURE_CONNECTION','MARVIN_TEST_TUNNEL_CLIENT','MARVIN_TEST_LIVE_DOWNLOAD',
            'MARVIN_CI_TRAY_DRIVER','TEST_CLIENT_VERSION','LEGACY_REVISION','QT_QPA_PLATFORM','QT_QUICK_BACKEND','QT_SCALE_FACTOR') {
        if (!$Environment.ContainsKey($key) -and (Test-Path "env:$key")) { $Environment[$key] = (Get-Item "env:$key").Value }
    }
    @{argv=$Arguments; env=$Environment} | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $work 'run.json') -Encoding utf8BOM
    $script = Join-Path $work 'run.ps1'
    @'
param($Python)
$ErrorActionPreference = 'Stop'
$id = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$hive = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$id"
$env:USERPROFILE = [Environment]::ExpandEnvironmentVariables($hive.ProfileImagePath)
$env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
$env:APPDATA = Join-Path $env:USERPROFILE 'AppData\Roaming'
[IO.Directory]::CreateDirectory($env:APPDATA) | Out-Null
[IO.Directory]::CreateDirectory($env:LOCALAPPDATA) | Out-Null
$env:TEMP = $PSScriptRoot
$env:TMP = $PSScriptRoot
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$plan = Get-Content -Raw (Join-Path $PSScriptRoot 'run.json') | ConvertFrom-Json
foreach ($value in $plan.env.psobject.Properties) { [Environment]::SetEnvironmentVariable($value.Name,$value.Value) }
$env:GIT_CONFIG_COUNT = '1'
$env:GIT_CONFIG_KEY_0 = 'safe.directory'
$env:GIT_CONFIG_VALUE_0 = (Get-Location).Path.Replace('\','/')
$argv = $plan.argv
$log = Join-Path $PSScriptRoot 'result.log'
& $Python -I -c 'import ctypes; assert not ctypes.windll.shell32.IsUserAnAdmin()' *> $log
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if ($argv[0] -eq 'tests/first_open_windows.py') {
    Start-Process "$env:SystemRoot\explorer.exe"
    Start-Sleep 5
    & $Python -c 'import win32gui as g,win32process as w,psutil as p; h=g.FindWindow("Shell_TrayWnd",None); e=p.Process(w.GetWindowThreadProcessId(h)[1]); print("QA new shell",e.pid,e.username()==p.Process().username()); assert e.username()==p.Process().username()'
    if ($LASTEXITCODE) {exit 2}
}
$ErrorActionPreference = 'Continue' 
& $Python @argv *>> $log
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script -Encoding utf8BOM
    Start-Service seclogon
    $credential = [pscredential]::new("$env:COMPUTERNAME\$user", $password)
    $shell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    if ($Arguments[0] -eq 'tests/first_open_windows.py') {
        # Ask only the shell of this disposable desktop to exit gracefully.
        & $Python -c 'import win32gui as g,win32process as w,psutil as p; h=g.FindWindow("Shell_TrayWnd",None); e=p.Process(w.GetWindowThreadProcessId(h)[1]); assert e.name().lower()=="explorer.exe" and e.username()==p.Process().username(); g.PostMessage(h,0x400+436,0,0); print("QA shell exit",e.wait(10))'
        if ($LASTEXITCODE) {throw 'Cannot release the disposable desktop'}
    }
    $child = Start-Process $shell -Credential $credential -LoadUserProfile -WorkingDirectory $checkout -PassThru -ArgumentList "-NoProfile -NonInteractive -File `"$script`" `"$Python`""
    if (!$child.WaitForExit(600000)) {
        $child.Kill($true)
        throw 'Ordinary Windows cases timed out'
    }
    $log = Join-Path $work 'result.log'
    if (!(Test-Path -LiteralPath $log)) { throw 'The ordinary account did not start the selected tests' }
    Get-Content -LiteralPath $log
    if ($child.ExitCode) { throw "Ordinary Windows tests exited with code $($child.ExitCode)" }
} finally {
    Remove-LocalUser -Name $user -ErrorAction SilentlyContinue
}
