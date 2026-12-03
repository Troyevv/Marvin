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
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:PYTHONHOME = Join-Path $env:RUNNER_TEMP 'absent-python'
$env:PYTHONPATH = $PSScriptRoot
$env:LOCALAPPDATA = $profile
$env:QT_QPA_PLATFORM = 'windows'
$env:QT_QUICK_BACKEND = 'software'
$env:PYTHONUTF8 = '1'
Push-Location $env:RUNNER_TEMP
try {
    & "$extract/python/python.exe" -I -X utf8 $test $extract $Version $Revision
} finally {
    Pop-Location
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

if ($env:MARVIN_UPDATE_PUBLIC_KEY -and $Version -notmatch '-acceptance\.') {
    $installer = Join-Path $env:RUNNER_TEMP 'marvin-installer'
    & "$PSScriptRoot/windows-installer.ps1" -Bundle $stage -Version $Version -Destination $installer -PublicKey $env:MARVIN_UPDATE_PUBLIC_KEY
    Copy-Item "$installer/*-Setup.exe", "$installer/*-full.nupkg" $OutputDirectory
}
