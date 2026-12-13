$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Disposable hosted Windows runner only' }
$Python = (Get-Command python.exe).Source
$checkout = (Get-Location).Path
$work = Join-Path $env:RUNNER_TEMP ('lab-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
Copy-Item -Recurse src $work
Copy-Item qa/secure/*.py $work
$stress = $env:STRESS -in @('one','two')
if ($stress) { Copy-Item standalone/build/Release/seed.exe $work }
if (!$stress -and $env:BOUNDS -ne 'true') { Copy-Item reference/build/WinDirStat_x64.exe "$work/ref.exe" }
Copy-Item standalone/build/Release/extract.exe $work
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
$creds = [pscredential]::new("$env:COMPUTERNAME\$user",$secret)
$sid = '*' + $account.SID.Value
$image = Join-Path $env:RUNNER_TEMP ('lab-' + [guid]::NewGuid().ToString('N') + '.vhdx')
try {
    $mb = if ($stress) { 6144 } elseif ($env:LARGE -eq 'true') { 1536 } else { 512 }
    $diskpart = Join-Path $env:RUNNER_TEMP 'attach.txt'
    @("create vdisk file=`"$image`" maximum=$mb type=expandable",'attach vdisk') | Set-Content $diskpart -Encoding ascii
    & diskpart.exe /s $diskpart
    if ($LASTEXITCODE) { throw 'VHDX creation failed' }
    $disk = Get-DiskImage -ImagePath $image | Get-Disk
    if (!$disk -or $disk.IsBoot -or $disk.IsSystem -or $disk.PartitionStyle -ne 'RAW' -or $disk.Size -ne ($mb * 1MB)) { throw 'Not our scratch disk' }
    Initialize-Disk -InputObject $disk -PartitionStyle GPT
    $part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter
    $vol = Format-Volume -Partition $part -FileSystem NTFS -NewFileSystemLabel 'Marvin analysis QA' -Confirm:$false
    $root = "$($vol.DriveLetter):\permitted"
    New-Item -ItemType Directory $root | Out-Null
    foreach ($directory in @($work,$root,(Split-Path -Parent $Python))) {
        $perm = if ($directory -eq (Split-Path -Parent $Python)) { 'RX' } else { 'M' }
        icacls $directory /grant ("${sid}:(OI)(CI)$perm") | Out-Null
        if ($LASTEXITCODE) { throw 'Account access setup failed' }
    }
    if ($env:BOUNDS -eq 'true') {
        # This one synthetic ancestor was created by the VM fixture administrator.
        # Let the unprivileged test principal edit its ACL, without inheritance.
        icacls $root /grant ("${sid}:(WDAC)") | Out-Null
        if ($LASTEXITCODE) { throw 'Could not prepare ancestor ACL test' }
    }
    Start-Service seclogon
    $launcher = "$work/launch.ps1"
    @'
param($python,$root,$mode,$trial,$mb)
$env:TEMP=$PSScriptRoot
$env:TMP=$PSScriptRoot
& $python -I -u "$PSScriptRoot/bench.py" $root $mode $trial $mb *> "$PSScriptRoot/last.log"
exit $LASTEXITCODE
'@ | Set-Content $launcher -Encoding utf8BOM
    function Invoke-Probe($mode,$trial) {
        Write-Host "$mode $trial $(Get-Date -Format o)"
        $p=Start-Process "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $creds -LoadUserProfile -WorkingDirectory $work -PassThru -ArgumentList "-NoProfile -NonInteractive -File `"$launcher`" `"$Python`" $root $mode $trial $mb"
        $waitMs = if ($mode -eq 'populate') { 1800000 } else { 300000 }
        if (!$p.WaitForExit($waitMs)) { $p.Kill($true); throw 'Probe timeout' }
        Get-Content "$work/last.log"
        if ($p.ExitCode) { throw "$mode $trial failed" }
    }
    if ($env:BOUNDS -eq 'true') { Invoke-Probe risks seed; Invoke-Probe bounds seed; return }
    if ($stress) {
        Invoke-Probe populate $env:STRESS
        Dismount-DiskImage -ImagePath $image | Out-Null
        $mounted=Mount-DiskImage -ImagePath $image -Access ReadOnly -PassThru
        $v=$mounted | Get-Disk | Get-Partition | Get-Volume | Where-Object FileSystemLabel -eq 'Marvin analysis QA'
        if (!$v.DriveLetter -or !($mounted | Get-Disk).IsReadOnly) { throw 'Cannot confirm isolated volume' }
        $root = "$($v.DriveLetter):\permitted"
        Invoke-Probe cold $env:STRESS
        Invoke-Probe warm $env:STRESS
        Invoke-Probe limit $env:STRESS
        return
    }
    Invoke-Probe create seed
    if ($env:TRACE -eq 'true') {
        $trace = Start-Process "$env:RUNNER_TEMP/tool/count.exe" -WorkingDirectory $checkout -ArgumentList "$work/data.jsonl" -PassThru -NoNewWindow
        try {
            for ($i=0;$i -lt 30 -and !(Test-Path ./ready) -and !$trace.HasExited;++$i) { Start-Sleep -Seconds 1 }
            if (!(Test-Path ./ready)) { throw 'Trace did not start' }
            foreach ($m in 'WP'.ToCharArray()) {
                Dismount-DiskImage -ImagePath $image | Out-Null
                $mounted=Mount-DiskImage -ImagePath $image -Access ReadOnly -PassThru
                $v=$mounted | Get-Disk | Get-Partition | Get-Volume | Where-Object FileSystemLabel -eq 'Marvin analysis QA'
                if (!$v.DriveLetter -or !($mounted | Get-Disk).IsReadOnly) { throw 'Bad test mount' }
                $root = "$($v.DriveLetter):\permitted"
                Invoke-Probe $m trace-cold
                Invoke-Probe $m trace-warm
            }
        } finally {
            Set-Content stop done
            if (!$trace.WaitForExit(30000) -or $trace.ExitCode) { throw 'Invalid ETW counts' }
        }
        return
    }
    $turn=0
    $orders = @('WP','PW','PW','WP')
    foreach ($order in $orders) {
        ++$turn
        foreach ($m in $order.ToCharArray()) {
            Dismount-DiskImage -ImagePath $image | Out-Null
            $mounted=Mount-DiskImage -ImagePath $image -Access ReadOnly -PassThru
            $v=$mounted | Get-Disk | Get-Partition | Get-Volume | Where-Object FileSystemLabel -eq 'Marvin analysis QA'
            if (!$v.DriveLetter -or !($mounted | Get-Disk).IsReadOnly) { throw 'Cannot confirm isolated volume' }
            $root = "$($v.DriveLetter):\permitted"
            Invoke-Probe $m "$turn-cold"
            Invoke-Probe $m "$turn-warm"
        }
    }
} finally {
    if (Test-Path "$work/data.jsonl" -PathType Leaf) { Copy-Item "$work/data.jsonl" "$checkout/data.jsonl" }
    Dismount-DiskImage -ImagePath $image -ErrorAction SilentlyContinue | Out-Null
    Remove-LocalUser -Name $user -ErrorAction SilentlyContinue
}
