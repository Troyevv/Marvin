# Prepare seven independently versioned, signed QA releases in order.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
# An installed client may have a uv-cache hard link to a mapped native DLL.
# Use private wheel files in the disposable package staging directories.
$env:UV_LINK_MODE = 'copy'
$revision = git rev-parse HEAD
$lab = $env:MARVIN_QA_RELEASES
$proof = $env:MARVIN_QA_EVIDENCE
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$versions = @('v0.1.0-preview.31', 'v0.1.0', 'v0.1.1-preview.1', 'v0.1.1-preview.2', 'v0.1.2', 'v0.1.143', 'v0.1.146')
$stableEngine = '1.2.158'
$stableBuild = $null
try {
    # Only the unsigned Stable bundle is independent of preview.31. Start it
    # before generating the disposable key. Keep all signing in this process.
    $stableTimer = [Diagnostics.Stopwatch]::StartNew()
    $stableBuild = Start-Job -WorkingDirectory (Get-Location).Path -ArgumentList $versions[1], $revision, $stableEngine -ScriptBlock {
        param($version, $revision, $engine)
        $ErrorActionPreference = 'Stop'
        $PSNativeCommandUseErrorActionPreference = $true
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $bundle = Join-Path $env:MARVIN_QA_RELEASES 'bundle-2'
        & ./packaging/windows-bundle.ps1 -Version $version -Revision $revision -Destination $bundle -VelopackVersion $engine 2>&1
        $clock.ElapsedMilliseconds
    }
    $env:MARVIN_SIGNING_KEY = & $python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
    $key = & $python -c "import os,base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;print(base64.b64encode(K.from_private_bytes(base64.b64decode(os.environ['MARVIN_SIGNING_KEY'])).public_key().public_bytes_raw()).decode())"
    foreach ($n in 1..7) {
        $version = $versions[$n-1]
        $engineVersion = if ($n -in @(2, 5)) { $stableEngine } else { '1.2.161' }
        $bundle = Join-Path $lab "bundle-$n"
        $release = Join-Path $lab $version
        $bundleRevision = $revision
        $timer = [Diagnostics.Stopwatch]::StartNew()
        if ($n -eq 1) {
            $zip = Join-Path $lab 'preview31.zip'
            Invoke-WebRequest "https://github.com/Troyevv/Marvin/releases/download/$version/Marvin-$version-Windows-x64.zip" -OutFile $zip
            if ((Get-FileHash $zip -Algorithm SHA256).Hash -ine '29ade686c33ef4eb1b3f4d5455872a0175b08a522e60371e7155d07611ec31f7') {
                throw 'Unexpected preview.31 release bundle'
            }
            New-Item -Type Directory $bundle | Out-Null
            tar.exe -xf $zip -C $bundle
            $bundleRevision = (Get-Content "$bundle/REVISION.txt" -Raw).Trim()
        } elseif ($n -eq 6) {
            $zip = Join-Path $lab 'stable143.zip'
            Invoke-WebRequest "https://github.com/Troyevv/Marvin/releases/download/$version/Marvin-$version-Windows-x64.zip" -OutFile $zip
            if ((Get-FileHash $zip -Algorithm SHA256).Hash -ine '8e89530372198db0307d3f039150563768d263872a10ebad6cd99a5bd17f681f') {
                throw 'Unexpected v0.1.143 bundle'
            }
            New-Item -ItemType Directory $bundle | Out-Null
            tar.exe -xf $zip -C $bundle
            $bundleRevision = (Get-Content "$bundle/REVISION.txt" -Raw).Trim()
            if ($bundleRevision -cne '1f318cb8a88ad209d766f629fb0019a27e903d9a') { throw 'Unexpected .143 revision' }
        } elseif ($n -eq 2) {
            Wait-Job $stableBuild | Out-Null
            $output = @(Receive-Job $stableBuild -ErrorAction Stop)
            if ($stableBuild.State -ne 'Completed') { throw "Stable build ended with $($stableBuild.State)" }
            $output | Select-Object -SkipLast 1
            $stableMs = [long]$output[-1]
            Write-Output "QA_STABLE wait_ms=$($timer.ElapsedMilliseconds) elapsed_ms=$($stableTimer.ElapsedMilliseconds)"
            $timer = $stableTimer
        } else {
            & ./packaging/windows-bundle.ps1 -Version $version -Revision $revision -Destination $bundle -VelopackVersion $engineVersion
        }
        $bundleMs = if ($n -eq 2) { $stableMs } else { $timer.ElapsedMilliseconds }
        $site = & "$bundle/python/python.exe" -I -c "import sysconfig;print(sysconfig.get_path('purelib'))"
        # These four synthetic releases precede the real .143 in the upgrade
        # chain. Its migrator must reject any database it does not recognize.
        # Build that historical module set before signing or creating any profile.
        # The final .146 candidate ships the complete current set, including Gaming.
        if ($n -in @(2, 3, 4, 5)) {
            Move-Item -LiteralPath "$site/marvin/gaming" -Destination (Join-Path $lab "future-gaming-$n")
            & "$bundle/python/python.exe" -I -c "from marvin.core.catalog import CATALOG; assert set(CATALOG.modules) == {'core','system','desktop','edgpt','dot','codex','media','steam'}"
        }
        # Only these disposable, locally signed QA packages receive the fixture.
        & $python packaging/update-qa-hook.py "$site/marvin/updates/transaction.py"
        Copy-Item packaging/update-qa-hook.py "$site/marvin_update_qa.py"
        @{release = $lab; evidence = $proof} | ConvertTo-Json | Set-Content "$site/marvin-qa-paths.json" -Encoding utf8NoBOM
        'import marvin_update_qa' | Set-Content "$site/update_qa.pth" -Encoding ascii
        if ($n -in @(3, 4)) {
            Add-Content "$site/marvin/runtime.py" '(Path(os.environ["MARVIN_QA_RELEASES"]) / "control" / "offline").touch()'
            Add-Content "$site/marvin/runtime.py" 'raise RuntimeError("QA: intentional candidate startup failure")'
        }
        $installerStart = $timer.ElapsedMilliseconds
        & ./packaging/windows-installer.ps1 -Bundle $bundle -Version $version -Destination $release -PublicKey $key -VelopackVersion $engineVersion
        $installerMs = $timer.ElapsedMilliseconds - $installerStart
        & $python tests/release_history_fixture.py $lab $version $bundleRevision
        & $python packaging/update-manifest.py $release $version $bundleRevision "$release/release-notes-v1.json"
        New-Item -ItemType File -Path (Join-Path $lab "$version.ready") | Out-Null
        Write-Output "QA_FIXTURE version=$version bundle_ms=$bundleMs installer_ms=$installerMs total_ms=$($timer.ElapsedMilliseconds) ready=$([DateTime]::UtcNow.ToString('o'))"
    }
} catch {
    $_.Exception.Message | Set-Content -LiteralPath (Join-Path $lab 'fixtures-failed.txt')
    throw
} finally {
    Remove-Item Env:MARVIN_SIGNING_KEY -ErrorAction SilentlyContinue
    if ($stableBuild) {
        Stop-Job $stableBuild
        Remove-Job $stableBuild
    }
}
