# Prepare five independently versioned, signed QA releases in order.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
# An installed client may have a uv-cache hard link to a mapped native DLL.
# Use private wheel files in the disposable package staging directories.
$env:UV_LINK_MODE = 'copy'
$revision = git rev-parse HEAD
$lab = $env:MARVIN_QA_RELEASES
$proof = $env:MARVIN_QA_EVIDENCE
$python = (Resolve-Path .venv/Scripts/python.exe).Path
try {
    $env:MARVIN_SIGNING_KEY = & $python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
    $key = & $python -c "import os,base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;print(base64.b64encode(K.from_private_bytes(base64.b64decode(os.environ['MARVIN_SIGNING_KEY'])).public_key().public_bytes_raw()).decode())"
    foreach ($n in 1..5) {
        $version = @('v0.1.0-preview.1', 'v0.1.0', 'v0.1.1-preview.1', 'v0.1.1-preview.2', 'v0.1.2')[$n-1]
        $engineVersion = if ($n -in @(2, 5)) { '1.2.161' } else { '1.2.158' }
        $bundle = Join-Path $lab "bundle-$n"
        $release = Join-Path $lab $version
        & ./packaging/windows-bundle.ps1 -Version $version -Revision $revision -Destination $bundle -VelopackVersion $engineVersion
        $site = & "$bundle/python/python.exe" -I -c "import sysconfig;print(sysconfig.get_path('purelib'))"
        # Only these disposable, locally signed QA packages receive the fixture.
        & $python packaging/update-qa-hook.py "$site/marvin/updates/transaction.py"
        Copy-Item packaging/update-qa-hook.py "$site/marvin_update_qa.py"
        @{release = $lab; evidence = $proof} | ConvertTo-Json | Set-Content "$site/marvin-qa-paths.json" -Encoding utf8NoBOM
        'import marvin_update_qa' | Set-Content "$site/update_qa.pth" -Encoding ascii
        if ($n -in @(3, 4)) {
            Add-Content "$site/marvin/runtime.py" '(Path(os.environ["MARVIN_QA_RELEASES"]) / "offline").touch()'
            Add-Content "$site/marvin/runtime.py" 'raise RuntimeError("QA: intentional candidate startup failure")'
        }
        & ./packaging/windows-installer.ps1 -Bundle $bundle -Version $version -Destination $release -PublicKey $key -VelopackVersion $engineVersion
        & $python tests/release_history_fixture.py $lab $version $revision
        & $python packaging/update-manifest.py $release $version $revision "$release/release-notes-v1.json"
        New-Item -ItemType File -Path (Join-Path $lab "$version.ready") | Out-Null
    }
} catch {
    $_.Exception.Message | Set-Content -LiteralPath (Join-Path $lab 'fixtures-failed.txt')
    throw
} finally {
    Remove-Item Env:MARVIN_SIGNING_KEY -ErrorAction SilentlyContinue
}
