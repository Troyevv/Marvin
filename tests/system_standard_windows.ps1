# CI only: packaged providers run under a disposable ordinary Windows account.
param([Parameter(Mandatory)][string]$Python, [switch]$VolumeScan, [switch]$SnapshotProbe)
if ($SnapshotProbe -and $VolumeScan) { throw 'Native snapshot probe is an independent early gate' }
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('analysis-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
if ($SnapshotProbe) {
    Copy-Item tests/native_snapshot_windows.py $work
} else {
    Copy-Item tests/test_system_diagnostics.py, tests/test_system_files.py, tests/test_system_lifecycle.py, tests/test_system_scan_cost.py $work
    Copy-Item tests/test_file_analytics.py, tests/test_native_file_snapshot.py, tests/test_native_directory_scan.py $work
    Copy-Item tests/test_snapshot_visibility.py, tests/test_snapshot_visibility_windows.py $work
    Copy-Item tests/test_file_analytics_migration.py, tests/test_volume_history.py, tests/test_file_analysis_security.py $work
    Copy-Item tests/snapshot_fixture.py, tests/native_snapshot_windows.py $work
    Copy-Item tests/system_scan_panel.py, tests/control_center_capture.py, tests/test_operations.py, docs/integration/system-tools.json $work
    if ($VolumeScan) { Copy-Item tests/system_volume_acceptance.py $work }
}
$aliasRoot = Join-Path ([IO.Path]::GetPathRoot($env:SystemRoot)) ('marvin-analysis-fixture-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $aliasRoot | Out-Null
# Formatting is restricted to this newly created scratch VHDX. Product scanning
# is ordinary-token only and does not create/read a filesystem journal.
$image = Join-Path $env:RUNNER_TEMP ('analysis-' + [guid]::NewGuid().ToString('N') + '.vhdx')
$diskpart = Join-Path $work 'attach.txt'
$sizeMiB = 512
@("create vdisk file=`"$image`" maximum=$sizeMiB type=expandable", 'attach vdisk') | Set-Content $diskpart -Encoding ascii
& diskpart.exe /s $diskpart | Out-Null
if ($LASTEXITCODE) { throw 'Isolated VHDX attach failed' }
$disk = Get-DiskImage -ImagePath $image | Get-Disk
if (!$disk -or $disk.IsBoot -or $disk.IsSystem -or $disk.PartitionStyle -ne 'RAW' -or
    $disk.Size -lt ($sizeMiB * 1MB) -or $disk.Size -gt (($sizeMiB + 1) * 1MB)) { throw 'Unexpected scratch disk' }
Initialize-Disk -InputObject $disk -PartitionStyle GPT
$part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter
$volume = Format-Volume -Partition $part -FileSystem NTFS -NewFileSystemLabel 'Marvin analysis QA' -Confirm:$false
$drive = [string]$volume.DriveLetter + ':'
if ($drive -eq $env:SystemDrive -or !(Get-Volume -DriveLetter $volume.DriveLetter).FileSystemLabel.Equals('Marvin analysis QA')) { throw 'Scratch volume identity mismatch' }
$fixtureRoot = New-Item -ItemType Directory -Path (Join-Path ($drive + '\') 'permitted')
$evidence = Join-Path $env:RUNNER_TEMP 'system-analysis-evidence'
$log = Join-Path $work 'native.log'
$script = Join-Path $work 'smoke.ps1'
$captures = Join-Path $work 'analysis-ui'
$patterns = if ($VolumeScan) { "'system_volume_acceptance.py'" } else {
    "'test_system*.py', 'test_file_analytics*.py', 'test_file_analysis_security.py', 'test_native_file_snapshot.py', 'test_native_directory_scan.py', 'test_snapshot_visibility*.py', 'test_volume_history.py'"
}
@"
`$env:MARVIN_TEST_LIFECYCLE = '1'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_95_CAPTURE_DIR = '$captures'
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:MARVIN_TEST_NTFS_ROOT = '$fixtureRoot'
`$env:MARVIN_SHORTNAME_FIXTURE_PARENT = '$aliasRoot'
`$suiteFailure = 0
foreach (`$pattern in $patterns) {
    & '$Python' -I -m unittest discover -s '$work' -p `$pattern -v *>> '$log'
    if (`$LASTEXITCODE) { `$suiteFailure = `$LASTEXITCODE }
}
exit `$suiteFailure
"@ | Set-Content $script -Encoding utf8BOM
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
$localImage = $null
try {
    $sid = '*' + $account.SID.Value
    foreach ($directory in @((Split-Path -Parent $Python), $fixtureRoot, $aliasRoot, $work)) {
        $rights = if ($directory -eq (Split-Path -Parent $Python)) { 'RX' } else { 'M' }
        icacls $directory /grant ("${sid}:(OI)(CI)$rights") | Out-Null
        if ($LASTEXITCODE) { throw 'Disposable account ACL setup failed' }
    }
    Start-Service seclogon
    $creds = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    function Invoke-StandardProcess([string]$scriptPath, [int]$timeout) {
        $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $creds -LoadUserProfile -WorkingDirectory $work -ArgumentList "-NoProfile -NonInteractive -File `"$scriptPath`"" -PassThru
        if (!$child.WaitForExit($timeout)) { $child.Kill($true); throw 'Native acceptance timeout' }
        return $child.ExitCode
    }
    if ($SnapshotProbe) {
        # A separate tiny non-NTFS volume verifies capability-based refusal or
        # success without changing the paired NTFS fixture or its filesystem.
        $localImage = Join-Path $env:RUNNER_TEMP ('analysis-local-' + [guid]::NewGuid().ToString('N') + '.vhdx')
        $localAttach = Join-Path $work 'attach-local.txt'
        @("create vdisk file=`"$localImage`" maximum=128 type=expandable", 'attach vdisk') | Set-Content $localAttach -Encoding ascii
        & diskpart.exe /s $localAttach | Out-Null
        if ($LASTEXITCODE) { throw 'Isolated non-NTFS VHDX attach failed' }
        $localDisk = Get-DiskImage -ImagePath $localImage | Get-Disk
        if (!$localDisk -or $localDisk.IsBoot -or $localDisk.IsSystem -or $localDisk.PartitionStyle -ne 'RAW' -or
            $localDisk.Size -lt 128MB -or $localDisk.Size -gt 129MB) { throw 'Unexpected non-NTFS scratch disk' }
        Initialize-Disk -InputObject $localDisk -PartitionStyle GPT
        $localPart = New-Partition -DiskNumber $localDisk.Number -UseMaximumSize -AssignDriveLetter
        $localVolume = Format-Volume -Partition $localPart -FileSystem exFAT -NewFileSystemLabel 'Marvin local QA' -Confirm:$false
        $localDrive = [string]$localVolume.DriveLetter + ':'
        if ($localDrive -eq $env:SystemDrive -or !(Get-Volume -DriveLetter $localVolume.DriveLetter).FileSystemLabel.Equals('Marvin local QA')) { throw 'Non-NTFS scratch volume identity mismatch' }
        $localRoot = New-Item -ItemType Directory -Path (Join-Path ($localDrive + '\') 'permitted')
        $snapshotScript = Join-Path $work 'snapshot.ps1'
        $snapshotLog = Join-Path $work 'snapshot.log'
        $snapshotResult = Join-Path $work 'native-snapshot.json'
        $snapshotEvidence = Join-Path $evidence 'snapshot'
        @"
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_TEST_NTFS_ROOT = '$fixtureRoot'
`$env:MARVIN_TEST_LOCAL_FS_ROOT = '$localRoot'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
& '$Python' -I '$work/native_snapshot_windows.py' --output '$snapshotResult' *> '$snapshotLog'
exit `$LASTEXITCODE
"@ | Set-Content $snapshotScript -Encoding utf8BOM
        try { $snapshotExit = Invoke-StandardProcess $snapshotScript 900000 }
        finally {
            New-Item -ItemType Directory -Path $snapshotEvidence -Force | Out-Null
            foreach ($artifact in @($snapshotLog, $snapshotResult)) {
                if (Test-Path -LiteralPath $artifact) { Copy-Item -LiteralPath $artifact -Destination $snapshotEvidence }
            }
            if (Test-Path -LiteralPath $snapshotLog) { Get-Content -LiteralPath $snapshotLog }
        }
        if ($snapshotExit -ne 0) { throw 'Early native RAM snapshot gate failed' }
        return
    }
    $waitMs = if ($VolumeScan) { 7200000 } else { 900000 }
    try { $smokeExit = Invoke-StandardProcess $script $waitMs }
    finally {
        New-Item -ItemType Directory -Path $evidence -Force | Out-Null
        if (Test-Path -LiteralPath $log) {
            Get-Content -LiteralPath $log
            Copy-Item -LiteralPath $log -Destination $evidence
            Get-Content -LiteralPath $log | Where-Object { $_ -match '^(FILE_ANALYSIS_COST|VOLUME_RESULT) ' } |
                Set-Content -LiteralPath (Join-Path $evidence 'measurements.txt') -Encoding utf8
        }
        if (Test-Path -LiteralPath $captures) {
            Get-ChildItem -LiteralPath $captures -File |
                Where-Object { $_.Extension -in '.png', '.webp', '.json' } | Copy-Item -Destination $evidence
        }
    }
    if ($smokeExit -ne 0) { throw 'Ordinary-token RAM analysis/provider checks failed' }
} finally {
    if ($localImage -and (Get-DiskImage -ImagePath $localImage -ErrorAction SilentlyContinue).Attached) {
        Dismount-DiskImage -ImagePath $localImage
    }
    Dismount-DiskImage -ImagePath $image
    Remove-LocalUser -Name $user
    Remove-Item -LiteralPath $aliasRoot -Recurse -Force
}
