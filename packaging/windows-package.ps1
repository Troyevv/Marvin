param(
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Revision,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$stage = Join-Path $env:RUNNER_TEMP 'Marvin bundle'
$extract = Join-Path $env:RUNNER_TEMP 'Распакованный Marvin x64'
$profile = Join-Path $env:RUNNER_TEMP 'Данные Marvin'
$zipName = "Marvin-$Version-Windows-x64.zip"
$zip = Join-Path $OutputDirectory $zipName

& "$PSScriptRoot/windows-bundle.ps1" -Destination $stage -Version $Version -Revision $Revision
New-Item -ItemType Directory -Path $OutputDirectory, $extract | Out-Null
# ZipFile uses Unicode paths on Windows, including the extraction directory.
[IO.Compression.ZipFile]::CreateFromDirectory($stage, $zip)
[IO.Compression.ZipFile]::ExtractToDirectory($zip, $extract)
$exe = Join-Path $extract 'Marvin.exe'
if ((Get-Item -LiteralPath $exe).VersionInfo.ProductVersion -cne $Version) {
    throw 'Windows ProductVersion does not match'
}

# Neither the launcher nor the test may use the checkout or another Python via PATH.
$test = Join-Path $env:RUNNER_TEMP 'windows-package-smoke.py'
Copy-Item "$PSScriptRoot/windows-smoke.py" $test
$smokeEnvironment = @{
    PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    PYTHONHOME = Join-Path $env:RUNNER_TEMP 'absent-python'
    PYTHONPATH = $PSScriptRoot
    LOCALAPPDATA = $profile
    QT_QPA_PLATFORM = 'windows'
    QT_QUICK_BACKEND = 'software'
    PYTHONUTF8 = '1'
}
$buildEnvironment = @{}
foreach ($name in $smokeEnvironment.Keys) {
    $buildEnvironment[$name] = [Environment]::GetEnvironmentVariable($name)
}
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = Join-Path $extract 'python/python.exe'
$start.WorkingDirectory = $env:RUNNER_TEMP
$start.UseShellExecute = $false
foreach ($argument in '-I', '-X', 'utf8', $test, $extract, $Version, $Revision) {
    $start.ArgumentList.Add($argument)
}
foreach ($name in $smokeEnvironment.Keys) {
    $start.Environment[$name] = $smokeEnvironment[$name]
}
try {
    $process = [Diagnostics.Process]::Start($start)
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "Portable smoke test exited with code $($process.ExitCode)" }
} finally {
    if ($process) { $process.Dispose() }
    foreach ($name in $smokeEnvironment.Keys) {
        if ([Environment]::GetEnvironmentVariable($name) -cne $buildEnvironment[$name]) {
            throw "Portable smoke test changed the build environment variable $name"
        }
    }
    if (Test-Path "$profile/Marvin/launcher.log") {
        Get-Content -LiteralPath "$profile/Marvin/launcher.log" -Tail 50
    }
    if (Test-Path "$profile/Marvin/user/runtime.log") {
        Get-Content -LiteralPath "$profile/Marvin/user/runtime.log" -Tail 50
    }
}

Copy-Item "$extract/REVISION.txt" $OutputDirectory
$hashes = foreach ($file in @($zip, (Join-Path $OutputDirectory 'REVISION.txt'))) {
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($file))"
}
$hashes | Set-Content -LiteralPath "$OutputDirectory/SHA256SUMS.txt" -Encoding ascii
if ($Version -match '-acceptance\.') {
    # Keep verification evidence in the job log, outside the three-file artifact.
    $built = (Get-Content -LiteralPath "$extract/REVISION.txt" -Raw).Trim()
    if ($built -cne $Revision) { throw 'Portable revision mismatch' }
    $scanner = @(Get-ChildItem -LiteralPath $extract -Recurse -File -Filter MarvinDirectoryScan.dll)
    if ($scanner.Count -ne 1 -or (Get-ChildItem -LiteralPath $extract -Recurse -File -Filter MarvinSnapshotProbe.dll)) {
        throw 'Expected exactly one product scanner and no test DLL'
    }
    Write-Host "PR Testing revision $built"
    $hashes | ForEach-Object { Write-Host $_ }
    foreach ($image in @($exe, $scanner[0].FullName)) {
        $hash = (Get-FileHash -LiteralPath $image -Algorithm SHA256).Hash.ToLowerInvariant()
        Write-Host "$hash  $([IO.Path]::GetFileName($image))"
    }
}

if ($env:MARVIN_UPDATE_PUBLIC_KEY -and $Version -notmatch '-acceptance\.') {
    $installer = Join-Path $env:RUNNER_TEMP 'marvin-installer'
    & "$PSScriptRoot/windows-installer.ps1" -Bundle $stage -Version $Version -Destination $installer -PublicKey $env:MARVIN_UPDATE_PUBLIC_KEY
    Copy-Item "$installer/*-Setup.exe", "$installer/*-full.nupkg" $OutputDirectory
}
