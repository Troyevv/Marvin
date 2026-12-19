# CI only: packaged providers run under a disposable ordinary Windows account.
param([Parameter(Mandatory)][string]$Python, [switch]$VolumeScan, [switch]$SnapshotProbe, [switch]$CompareWinDirStat, [switch]$MillionProbe)
if ($MillionProbe -and !$SnapshotProbe) { throw 'Scale probe requires the isolated snapshot gate' }
if ($SnapshotProbe -and $VolumeScan) { throw 'Native snapshot probe is an independent early gate' }
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('analysis-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
if ($SnapshotProbe) {
    Copy-Item tests/native_snapshot_windows.py $work
    $probeBuild = Join-Path $env:RUNNER_TEMP 'mit-probe-build'
    cmake -S native/system-directory-scan -B $probeBuild -A x64 -DBUILD_TESTING=ON -DMARVIN_SNAPSHOT_PROBE=ON
    if ($LASTEXITCODE) { throw 'Snapshot probe configuration failed' }
    cmake --build $probeBuild --config Release --target MarvinDirectoryScan
    if ($LASTEXITCODE) { throw 'Snapshot probe build failed' }
    Copy-Item "$probeBuild/Release/MarvinSnapshotProbe.dll" $work
} else {
    Copy-Item tests/test_system_commands.py, tests/test_system_diagnostics.py, tests/test_system_files.py, tests/test_system_lifecycle.py, tests/test_system_scan_cost.py $work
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
$sizeMiB = if ($MillionProbe) { 4096 } else { 512 }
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
if ($MillionProbe) {
    $mounted = Get-Partition -DriveLetter $volume.DriveLetter
    if ($drive -notmatch '^[A-Z]:$' -or $drive -in @('C:', 'D:') -or
        $mounted.DiskNumber -ne $disk.Number -or $mounted.PartitionNumber -ne $part.PartitionNumber -or
        $volume.FileSystem -ne 'NTFS') { throw 'Scale probe requires the newly created NTFS VHDX' }
}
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
    "STANDARD_SUITE_START pattern=`$pattern" >> '$log'
    & '$Python' -I -X faulthandler -m unittest discover -s '$work' -p `$pattern -v *>> '$log'
    `$patternExit = `$LASTEXITCODE
    "STANDARD_SUITE_EXIT pattern=`$pattern code=`$patternExit" >> '$log'
    if (`$patternExit) { `$suiteFailure = `$patternExit }
}
exit `$suiteFailure
"@ | Set-Content $script -Encoding utf8BOM
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
$localImage = $null
try {
    # Run the same packaged DLL and System regressions on the disposable
    # VHDX before granting the standard test account access to the scripts.
    if (!$SnapshotProbe -and !$VolumeScan) {
        New-Item -ItemType Directory -Path $evidence -Force | Out-Null
        $adminLog = Join-Path $evidence 'admin.log'
        $env:MARVIN_TEST_NTFS_ROOT = "$fixtureRoot"
        $env:MARVIN_QA_ELEVATED = '1'
        try {
            & $Python -I -m unittest discover -s $work -p test_system_scan_cost.py -k ScanCost -v *> $adminLog
            $adminExit = $LASTEXITCODE
            Get-Content -LiteralPath $adminLog
            if ($adminExit -ne 0 -or !(Select-String -LiteralPath $adminLog -SimpleMatch '"administrator"')) {
                throw 'Elevated NTFS analysis failed'
            }
        } finally {
            Remove-Item Env:MARVIN_QA_ELEVATED, Env:MARVIN_TEST_NTFS_ROOT -ErrorAction SilentlyContinue
        }
    }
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
        $compareReference = if ($CompareWinDirStat) { '1' } else { '' }
        $snapshotScript = Join-Path $work 'snapshot.ps1'
        $snapshotLog = Join-Path $work 'snapshot.log'
        $snapshotResult = Join-Path $work 'native-snapshot.json'
        $snapshotEvidence = Join-Path $evidence 'snapshot'
        New-Item -ItemType Directory -Path $snapshotEvidence -Force | Out-Null
        # A separate tiny non-NTFS volume verifies capability-based refusal or
        # success without changing the paired NTFS fixture or its filesystem.
        # A setup failure must preserve the earlier NTFS evidence. The Python
        # gate still requires this root after the NTFS tests; it never skips it.
        $localImage = Join-Path $env:RUNNER_TEMP ('analysis-local-' + [guid]::NewGuid().ToString('N') + '.vhdx')
        $localLabel = 'MRVLOCALQA'
        $localRoot = $null
        $localSetupFailure = $null
        $localSetup = [ordered]@{ image = $localImage; requested_label = $localLabel; phase = 'attach';
            disk = $null; partition = $null; formatted_volume = $null; volume = $null;
            bound_disk = $null; mounted_partition = $null; passed = $false; error = $null }
        try {
            $localAttach = Join-Path $work 'attach-local.txt'
            @("create vdisk file=`"$localImage`" maximum=128 type=expandable", 'attach vdisk') | Set-Content $localAttach -Encoding ascii
            & diskpart.exe /s $localAttach | Out-Null
            if ($LASTEXITCODE) { throw 'Isolated non-NTFS VHDX attach failed' }
            $localDisk = Get-DiskImage -ImagePath $localImage | Get-Disk
            $localSetup.disk = $localDisk | Select-Object Number, Size, PartitionStyle, IsBoot, IsSystem
            if (!$localDisk -or $localDisk.IsBoot -or $localDisk.IsSystem -or $localDisk.PartitionStyle -ne 'RAW' -or
                $localDisk.Size -lt 128MB -or $localDisk.Size -gt 129MB) { throw 'Unexpected non-NTFS scratch disk' }
            $localSetup.phase = 'partition'
            Initialize-Disk -InputObject $localDisk -PartitionStyle GPT
            $localPart = New-Partition -DiskNumber $localDisk.Number -UseMaximumSize -AssignDriveLetter
            $localSetup.partition = $localPart | Select-Object DiskNumber, PartitionNumber, DriveLetter, Size
            if ($localPart.DiskNumber -ne $localDisk.Number -or [string]$localPart.DriveLetter -notmatch '^[A-Za-z]$' -or
                ([string]$localPart.DriveLetter + ':') -eq $env:SystemDrive) { throw 'Unsafe non-NTFS scratch partition' }
            $localSetup.phase = 'format'
            $formattedVolume = Format-Volume -Partition $localPart -FileSystem exFAT -NewFileSystemLabel $localLabel -Confirm:$false
            $localSetup.formatted_volume = $formattedVolume | Select-Object DriveLetter, FileSystem, FileSystemType, FileSystemLabel, UniqueId
            $localSetup.phase = 'identity'
            # Re-resolve through the created disk/partition, not the formatter's
            # returned drive letter. Verify the drive still names that partition.
            $boundDisk = Get-DiskImage -ImagePath $localImage | Get-Disk
            $localPart = Get-Partition -DiskNumber $localDisk.Number -PartitionNumber $localPart.PartitionNumber
            $localVolume = Get-Volume -Partition $localPart
            $localSetup.partition = $localPart | Select-Object DiskNumber, PartitionNumber, DriveLetter, Size
            $localSetup.volume = $localVolume | Select-Object DriveLetter, FileSystem, FileSystemType, FileSystemLabel, UniqueId
            $localSetup.bound_disk = $boundDisk | Select-Object Number, Size, PartitionStyle, IsBoot, IsSystem
            if ([string]$localPart.DriveLetter -notmatch '^[A-Za-z]$') { throw 'Non-NTFS scratch volume has no drive letter' }
            $localDrive = [string]$localPart.DriveLetter + ':'
            $mountedPart = Get-Partition -DriveLetter $localPart.DriveLetter
            $localSetup.mounted_partition = $mountedPart | Select-Object DiskNumber, PartitionNumber, DriveLetter, Size
            if (!$boundDisk -or $boundDisk.Number -ne $localDisk.Number -or $boundDisk.IsBoot -or $boundDisk.IsSystem -or
                $boundDisk.Size -lt 128MB -or $boundDisk.Size -gt 129MB -or
                $mountedPart.DiskNumber -ne $boundDisk.Number -or $mountedPart.PartitionNumber -ne $localPart.PartitionNumber -or
                $localDrive -eq $env:SystemDrive -or $localVolume.DriveLetter -ne $localPart.DriveLetter -or
                ![string]::Equals([string]$localVolume.FileSystem, 'exFAT', [StringComparison]::OrdinalIgnoreCase) -or
                ![string]::Equals([string]$localVolume.FileSystemLabel, $localLabel, [StringComparison]::OrdinalIgnoreCase)) {
                throw 'Non-NTFS scratch volume identity mismatch'
            }
            $localSetup.phase = 'fixture_root'
            $localRoot = New-Item -ItemType Directory -Path (Join-Path ($localDrive + '\') 'permitted')
            $localSetup.passed = $true
        } catch {
            $localSetupFailure = $_
            $localSetup.error = $_.Exception.Message
            Write-Warning ('Non-NTFS fixture setup failed; collecting NTFS evidence before failing the gate: ' + $localSetup.error)
        } finally {
            $localSetup | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $snapshotEvidence 'local-filesystem-setup.json') -Encoding utf8
            Write-Host ('LOCAL_FILESYSTEM_SETUP ' + ($localSetup | ConvertTo-Json -Depth 5 -Compress))
        }
        @"
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_TEST_NTFS_ROOT = '$fixtureRoot'
`$env:MARVIN_TEST_LOCAL_FS_ROOT = '$localRoot'
`$env:MARVIN_QA_COMPARE_WDS = '$compareReference'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
& '$Python' -I '$work/native_snapshot_windows.py' --mit-probe --output '$snapshotResult' *> '$snapshotLog'
exit `$LASTEXITCODE
"@ | Set-Content $snapshotScript -Encoding utf8BOM
        try { $snapshotExit = Invoke-StandardProcess $snapshotScript 900000 }
        finally {
            New-Item -ItemType Directory -Path $snapshotEvidence -Force | Out-Null
            Get-ChildItem -LiteralPath $work -Filter 'reference-?-*.png' -File | Copy-Item -Destination $snapshotEvidence
            foreach ($artifact in @($snapshotLog, $snapshotResult)) {
                if (Test-Path -LiteralPath $artifact) { Copy-Item -LiteralPath $artifact -Destination $snapshotEvidence }
            }
            if (Test-Path -LiteralPath $snapshotLog) { Get-Content -LiteralPath $snapshotLog }
        }
        if ($localSetupFailure) { throw $localSetupFailure }
        if ($snapshotExit -ne 0) { throw 'Early native RAM snapshot gate failed' }
        if ($MillionProbe) {
            $scaleScript = Join-Path $work 'million.ps1'
            $scaleLog = Join-Path $work 'million.log'
            $scaleResult = Join-Path $work 'million.json'
            @"
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_TEST_NTFS_ROOT = '$fixtureRoot'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
& '$Python' -I '$work/native_snapshot_windows.py' --mit-million --output '$scaleResult' *> '$scaleLog'
exit `$LASTEXITCODE
"@ | Set-Content $scaleScript -Encoding utf8BOM
            try { $scaleExit = Invoke-StandardProcess $scaleScript 1800000 }
            finally {
                foreach ($artifact in @($scaleLog, $scaleResult)) {
                    if (Test-Path -LiteralPath $artifact) { Copy-Item -LiteralPath $artifact -Destination $snapshotEvidence }
                }
                if (Test-Path -LiteralPath $scaleLog) { Get-Content -LiteralPath $scaleLog }
            }
            if ($scaleExit -ne 0 -or !(Test-Path -LiteralPath $scaleResult)) { throw 'Native million probe failed' }
        }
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
