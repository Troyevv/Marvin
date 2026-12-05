param(
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory)][string]$Revision,
    [switch]$VerifyInstallation
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

if ($Revision -cnotmatch '^[a-f0-9]{40}$' -or (git rev-parse HEAD) -cne $Revision) {
    throw 'The index helper revision must match the checkout'
}
$build = Join-Path $env:RUNNER_TEMP ('marvin-file-index-' + [guid]::NewGuid().ToString('N'))
$target = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'MarvinFileIndex'
if ($VerifyInstallation -and ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or (Test-Path -LiteralPath $target))) {
    throw 'Installation tests require a fresh GitHub runner with no existing helper'
}
try {
    New-Item -ItemType Directory -Path $build | Out-Null
    $archive = Join-Path $build 'source.zip'
    # Build committed sources only, including the independent MSI recipe.
    git archive --format=zip "--output=$archive" $Revision -- native/system-file-index
    Expand-Archive -LiteralPath $archive -DestinationPath $build
    $source = Join-Path $build 'native/system-file-index'
    $cmake = Join-Path $build 'cmake'
    cmake -S $source -B $cmake -A x64
    cmake --build $cmake --config Release
    ctest --test-dir $cmake -C Release --output-on-failure
    $image = Get-Item (Join-Path $cmake 'Release/MarvinFileIndex.exe')
    $version = $image.VersionInfo.ProductVersion
    $msi = Join-Path $Destination 'MarvinFileIndex-x64.msi'
    uv run --python 3.12 --no-project python -I "$source/build_package.py" $image.FullName $Destination $Revision $version
    $receipt = [ordered]@{
        product='MarvinFileIndex'; protocol=1; version=$version; revision=$Revision
        filename='MarvinFileIndex-x64.msi'; size=(Get-Item $msi).Length
        sha256=(Get-FileHash -LiteralPath $msi).Hash.ToLowerInvariant()
        exe_sha256=(Get-FileHash -LiteralPath $image.FullName).Hash.ToLowerInvariant()
    }
    $receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Destination 'MarvinFileIndex-manifest.json') -Encoding utf8NoBOM
    Write-Host "MARVIN_INDEX_MSI_SHA256 $($receipt.sha256)"
    Write-Host "MARVIN_INDEX_IMAGE_SHA256 $($receipt.exe_sha256)"
    Write-Host "MARVIN_INDEX_PACKAGE_REVISION $Revision"
    if ($VerifyInstallation) {
        $installer = Join-Path ([Environment]::SystemDirectory) 'msiexec.exe'
        # Install/uninstall ONLY on this fresh hosted VM. Normal Marvin and its
        # PR Testing coordinator never call Windows Installer for this product.
        try {
            $process = Start-Process -FilePath $installer -ArgumentList "/i `"$msi`" /qn /norestart" -Wait -PassThru
            if ($process.ExitCode -ne 0) { throw "Helper MSI install failed: $($process.ExitCode)" }
            if ((Get-FileHash -LiteralPath "$target/MarvinFileIndex.exe").Hash -ine $receipt.exe_sha256) {
                throw 'The machine image differs from the measured executable'
            }
            uv run --locked --python 3.12 python -I tests/index_helper_install_check.py
            # A different package at the same version must not replace the
            # approved machine image/receipt. Only this VM receives this fixture.
            $conflictDir = Join-Path $build 'same-version-fixture'
            $fixtureRevision = if ($Revision -ceq ('f' * 40)) { '0' * 40 } else { 'f' * 40 }
            uv run --python 3.12 --no-project python -I "$source/build_package.py" $image.FullName $conflictDir $fixtureRevision $version
            $conflict = Join-Path $conflictDir 'MarvinFileIndex-x64.msi'
            $process = Start-Process -FilePath $installer -ArgumentList "/i `"$conflict`" /qn /norestart" -Wait -PassThru
            if ($process.ExitCode -notin 1603, 1638) { throw "Expected same-version refusal, got $($process.ExitCode)" }
            $installedIdentity = Get-Content -Raw -LiteralPath "$target/MarvinFileIndex.identity.json" | ConvertFrom-Json
            if ($installedIdentity.revision -cne $Revision) { throw 'The installed helper identity was replaced' }
        } finally {
            if (Test-Path -LiteralPath "$target/MarvinFileIndex.exe") {
                $process = Start-Process -FilePath $installer -ArgumentList "/x `"$msi`" /qn /norestart" -Wait -PassThru
                if ($process.ExitCode -ne 0) { throw "Helper MSI removal failed: $($process.ExitCode)" }
            }
        }
        if (Test-Path -LiteralPath $target) { throw 'Installed helper was not fully removed' }
    }
} finally {
    if (Test-Path -LiteralPath $build) { Remove-Item -Recurse -Force -LiteralPath $build }
}
