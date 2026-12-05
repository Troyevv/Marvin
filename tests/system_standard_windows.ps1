# CI only: exercise the packaged runtime on a disposable, non-administrator account.
param([Parameter(Mandatory)][string]$Python, [switch]$VolumeScan, [switch]$MillionIndex, [switch]$SnapshotProbe)
if ($SnapshotProbe -and ($VolumeScan -or $MillionIndex)) {
    throw 'Native snapshot probe is a separate early stage on its own disposable NTFS tree'
}
if ($MillionIndex -and ($VolumeScan -or !$env:MARVIN_INDEX_BASELINE_SRC)) {
    throw 'Paired million-file testing requires a PR baseline and the disposable VHDX scenario'
}
$ErrorActionPreference = 'Stop'
$work = Join-Path $env:RUNNER_TEMP ('r31-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory $work | Out-Null
Copy-Item tests/test_system_diagnostics.py, tests/test_system_files.py, tests/test_system_lifecycle.py, tests/test_system_journal.py, tests/test_system_index.py, tests/test_system_scan_cost.py $work
Copy-Item tests/index_cost95.py, tests/test_system_index_status.py, tests/index_ordinary_windows.py, tests/index_restart_probe.py, tests/index_physical_comparison95.py $work
Copy-Item tests/test_index_*.py, tests/test_directory_*.py, tests/test_native_directory_scan.py $work
Copy-Item tests/index_status_capture.py, tests/system_scan_panel.py, tests/control_center_capture.py, tests/test_operations.py, docs/integration/system-tools.json $work
if ($SnapshotProbe) { Copy-Item tests/native_snapshot_windows.py $work }
$beforeDir = $null
if (!$SnapshotProbe -and !$VolumeScan -and $env:MARVIN_ORDINARY_BEFORE_SRC) {
    $beforeDir = Join-Path $env:RUNNER_TEMP ('index95-ordinary-before-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $beforeDir | Out-Null
    Copy-Item (Join-Path $env:MARVIN_ORDINARY_BEFORE_SRC 'marvin') $beforeDir -Recurse
}
$baseDir = $null
if (!$SnapshotProbe -and !$VolumeScan -and $env:MARVIN_INDEX_BASELINE_SRC) {
    # A different account runs the actual benchmark. Copy only the immutable source
    # package, outside the writable test output and outside the installed runtime.
    $baseDir = Join-Path $env:RUNNER_TEMP ('index95-base-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $baseDir | Out-Null
    Copy-Item (Join-Path $env:MARVIN_INDEX_BASELINE_SRC 'marvin') $baseDir -Recurse
}
$aliasRoot = Join-Path ([IO.Path]::GetPathRoot($env:SystemRoot)) ('marvin-r32-fixture-' + [guid]::NewGuid().ToString('N'))
New-Item -Type Directory $aliasRoot | Out-Null
$pattern = 'test_system*.py'
# The long PR gate repeats the 100k interruption against each revision twenty times.
$waitMs = if ($MillionIndex) { 900000 } else { 540000 }
if ($VolumeScan) {
    Copy-Item tests/system_volume_acceptance.py $work
    $pattern = 'system_volume_acceptance.py'
    $waitMs = 7200000
}
# Legacy index checks require a journal; the RAM snapshot probe does not create one.
# Formatting is restricted to the disk returned for this newly created VHDX.
$image = Join-Path $env:RUNNER_TEMP ('journal-' + [guid]::NewGuid().ToString('N') + '.vhdx')
$diskpart = Join-Path $work 'attach.txt'
$sizeMiB = if ($MillionIndex) { 3072 } elseif ($SnapshotProbe) { 512 } else { 320 }
@("create vdisk file=`"$image`" maximum=$sizeMiB type=expandable", "attach vdisk") | Set-Content $diskpart -Encoding ascii
& diskpart.exe /s $diskpart | Out-Null
if ($LASTEXITCODE) { throw 'Isolated VHDX attach failed' }
$disk = Get-DiskImage -ImagePath $image | Get-Disk
if (!$disk -or $disk.IsBoot -or $disk.IsSystem -or $disk.PartitionStyle -ne 'RAW' -or
    $disk.Size -lt ($sizeMiB * 1MB) -or $disk.Size -gt (($sizeMiB + 1) * 1MB)) { throw 'Unexpected scratch disk' }
Initialize-Disk -InputObject $disk -PartitionStyle GPT
$part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter
$volume = Format-Volume -Partition $part -FileSystem NTFS -NewFileSystemLabel 'Marvin journal QA' -Confirm:$false
$drive = [string]$volume.DriveLetter + ':'
if ($drive -eq $env:SystemDrive -or !(Get-Volume -DriveLetter $volume.DriveLetter).FileSystemLabel.Equals('Marvin journal QA')) { throw 'Scratch volume identity mismatch' }
if (!$SnapshotProbe) {
    & fsutil usn createjournal m=16777216 a=4194304 $drive | Out-Null
    if ($LASTEXITCODE) { throw 'Scratch journal setup failed' }
}
$journalRoot = New-Item -ItemType Directory -Path (Join-Path ($drive + '\') 'permitted')
$log = Join-Path $work 'native.log'
$script = Join-Path $work 'smoke.ps1'
$captures = Join-Path $work 'index-ui'
$evidence = Join-Path $env:RUNNER_TEMP 'system-index-evidence'
$metrics = Join-Path $evidence 'measurements.txt'
$costCommand = ''
if (!$SnapshotProbe -and !$VolumeScan) {
    $trials = if ($MillionIndex) { 20 } else { 3 }
    $baseArg = if ($baseDir) { "--baseline-src '$baseDir'" } else { '' }
    $costCommand = @"
foreach (`$suite in 'test_index_*.py', 'test_directory_*.py', 'test_native_directory_scan.py') {
    & '$Python' -I -m unittest discover -s '$work' -p `$suite -v *>> '$log'
    if (`$LASTEXITCODE) { `$suiteFailure = `$LASTEXITCODE }
}
& '$Python' -I '$work/index_cost95.py' --files 100000 --trials $trials $baseArg *>> '$log'
if (`$LASTEXITCODE) { `$suiteFailure = `$LASTEXITCODE }
"@
}
@"
`$env:MARVIN_TEST_LIFECYCLE = '1'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_95_CAPTURE_DIR = '$captures'
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:MARVIN_TEST_NTFS_ROOT = '$journalRoot'
`$env:MARVIN_SHORTNAME_FIXTURE_PARENT = '$aliasRoot'
`$suiteFailure = 0
& '$Python' -I -m unittest discover -s '$work' -p '$pattern' -v *> '$log'
if (`$LASTEXITCODE) { `$suiteFailure = `$LASTEXITCODE }
$costCommand
exit `$suiteFailure
"@ | Set-Content $script -Encoding utf8BOM
$user = 'mrv' + [guid]::NewGuid().ToString('N').Substring(0,12)
$secret = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aA1!') -AsPlainText -Force
$account = New-LocalUser -Name $user -Password $secret
try {
    $sid = '*' + $account.SID.Value
    foreach ($sourceDir in @($baseDir, $beforeDir)) {
        if (!$sourceDir) { continue }
        icacls $sourceDir /grant ("${sid}:(OI)(CI)RX") | Out-Null
        if ($LASTEXITCODE) { throw 'Baseline source ACL failed' }
    }
    icacls (Split-Path -Parent $Python) /grant ("${sid}:(OI)(CI)RX") | Out-Null
    if ($LASTEXITCODE) { throw 'Package ACL failed' }
    icacls $journalRoot /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Scratch volume ACL failed' }
    icacls $aliasRoot /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Fixture ACL failed' }
    icacls $work /grant ("${sid}:(OI)(CI)M") | Out-Null
    if ($LASTEXITCODE) { throw 'Test output ACL failed' }
    Start-Service seclogon
    $creds = [pscredential]::new("$env:COMPUTERNAME\$user", $secret)
    function Invoke-StandardProcess([string]$scriptPath, [int]$timeout) {
        $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Credential $creds -LoadUserProfile -WorkingDirectory $work -ArgumentList "-NoProfile -NonInteractive -File `"$scriptPath`"" -PassThru
        if (!$child.WaitForExit($timeout)) { $child.Kill($true); throw 'Native acceptance timeout' }
        return $child.ExitCode
    }
    if ($SnapshotProbe) {
        $snapshotScript = Join-Path $work 'snapshot.ps1'
        $snapshotLog = Join-Path $work 'snapshot.log'
        $snapshotResult = Join-Path $work 'native-snapshot.json'
        $snapshotEvidence = Join-Path $evidence 'snapshot'
        @"
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_TEST_NTFS_ROOT = '$journalRoot'
`$env:MARVIN_REQUIRE_STANDARD_DIAGNOSTICS = '1'
& '$Python' -I '$work/native_snapshot_windows.py' --output '$snapshotResult' *> '$snapshotLog'
exit `$LASTEXITCODE
"@ | Set-Content $snapshotScript -Encoding utf8BOM
        try {
            $snapshotExit = Invoke-StandardProcess $snapshotScript 900000
        } finally {
            New-Item -ItemType Directory -Path $snapshotEvidence -Force | Out-Null
            foreach ($artifact in @($snapshotLog, $snapshotResult)) {
                if (Test-Path -LiteralPath $artifact) {
                    Copy-Item -LiteralPath $artifact -Destination $snapshotEvidence
                }
            }
            if (Test-Path -LiteralPath $snapshotLog) { Get-Content -LiteralPath $snapshotLog }
        }
        if ($snapshotExit -ne 0) { throw 'Early native RAM snapshot gate failed; do not expand integration work' }
        return
    }
    if (!$VolumeScan) {
        $ordinaryScript = Join-Path $work 'ordinary.ps1'
        $ordinaryLog = Join-Path $work 'ordinary.log'
        $pairedArg = ''
        $beforeCommand = ''
        if ($beforeDir) {
            $pairedArg = '--paired'
            $beforeCommand = @"
& '$Python' -I '$work/index_ordinary_windows.py' --paired --before-source '$beforeDir' *>> '$ordinaryLog'
if (`$LASTEXITCODE) { exit `$LASTEXITCODE }
"@
        }
        @"
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:PYTHONUTF8 = '1'
`$env:MARVIN_TEST_NTFS_ROOT = '$journalRoot'
$beforeCommand
& '$Python' -I '$work/index_ordinary_windows.py' $pairedArg *>> '$ordinaryLog'
if (`$LASTEXITCODE) { exit `$LASTEXITCODE }
& '$Python' -I '$work/index_ordinary_windows.py' $pairedArg --requested *>> '$ordinaryLog'
exit `$LASTEXITCODE
"@ | Set-Content $ordinaryScript -Encoding utf8BOM
        $ordinaryExit = Invoke-StandardProcess $ordinaryScript 900000
        if (Test-Path -LiteralPath $ordinaryLog) {
            Get-Content -LiteralPath $ordinaryLog
            New-Item -ItemType Directory -Path $evidence -Force | Out-Null
            Get-Content -LiteralPath $ordinaryLog | Where-Object { $_ -match '^INDEX_ORDINARY95 ' } |
                Set-Content -LiteralPath (Join-Path $evidence 'ordinary-deep.txt') -Encoding utf8
        }
        if ($ordinaryExit -ne 0) { throw 'Ordinary NTFS acceptance failed' }
    }
    $smokeExit = Invoke-StandardProcess $script $waitMs
    if (Test-Path $log) { Get-Content $log }
    if (!$VolumeScan) {
        New-Item -ItemType Directory -Path $evidence -Force | Out-Null
        if (Test-Path -LiteralPath $captures) {
            Get-ChildItem -LiteralPath $captures -File |
                Where-Object { $_.Extension -in '.png', '.webp' } |
                Copy-Item -Destination $evidence
        }
        if ($env:MARVIN_INDEX_BASELINE_SHA) {
            "INDEX_COST95_BASE_SHA $env:MARVIN_INDEX_BASELINE_SHA" | Set-Content $metrics -Encoding utf8
        }
        if (Test-Path $log) {
            Get-Content $log | Where-Object { $_ -match '^INDEX_COST95(?:_REVISION)? ' } |
                Add-Content $metrics -Encoding utf8
        }
    }
    if ($smokeExit -ne 0) { throw 'Standard-token smoke failed' }
    if ($MillionIndex) {
        # Build the million-name tree separately, under the same standard account.
        $largeScript = Join-Path $work 'million.ps1'
        $largeLog = Join-Path $work 'million.log'
        @"
`$env:PYTHONUTF8 = '1'
`$env:TEMP = '$work'
`$env:TMP = '$work'
`$env:MARVIN_TEST_NTFS_ROOT = '$journalRoot'
& '$Python' -I '$work/index_cost95.py' --files 1000000 --trials 0 $baseArg *> '$largeLog'
exit `$LASTEXITCODE
"@ | Set-Content $largeScript -Encoding utf8BOM
        $largeExit = Invoke-StandardProcess $largeScript 2400000
        if (Test-Path -LiteralPath $largeLog) {
            Get-Content $largeLog
            Get-Content $largeLog | Where-Object { $_ -match '^INDEX_COST95(?:_REVISION)? ' } |
                Add-Content $metrics -Encoding utf8
        }
        if ($largeExit -ne 0) { throw 'Paired million-file NTFS benchmark failed' }
    }
} finally {
    Dismount-DiskImage -ImagePath $image
    Remove-LocalUser -Name $user
    Remove-Item -LiteralPath $aliasRoot -Recurse -Force
}
