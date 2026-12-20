$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
# An installed client may have a uv-cache hard link to a mapped native DLL.
# Use private wheel files in the disposable package staging directories.
$env:UV_LINK_MODE = 'copy'
$revision = git rev-parse HEAD
$lab = $env:MARVIN_QA_RELEASES
$proof = $env:MARVIN_QA_EVIDENCE
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$versions = Get-Content -Raw "$lab/versions.json" | ConvertFrom-Json
try {
    $env:MARVIN_SIGNING_KEY = & $python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
    $key = & $python -c "import os,base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;print(base64.b64encode(K.from_private_bytes(base64.b64decode(os.environ['MARVIN_SIGNING_KEY'])).public_key().public_bytes_raw()).decode())"
    foreach ($n in 1..3) {
        $version = $versions[$n-1]
        $bundle = Join-Path $lab "bundle-$n"
        $release = Join-Path $lab $version
        $bundleRevision = $revision
        if ($n -eq 1) {
            $bundleRevision = (Get-Content "$bundle/REVISION.txt" -Raw).Trim()
        } else {
            & ./packaging/windows-bundle.ps1 -Version $version -Revision $revision -Destination $bundle
        }
        $site = & "$bundle/python/python.exe" -I -c "import sysconfig;print(sysconfig.get_path('purelib'))"
        # Only these disposable, locally signed QA packages receive the fixture.
        & $python packaging/update-qa-hook.py "$site/marvin/updates/transaction.py"
        Copy-Item packaging/update-qa-hook.py "$site/marvin_update_qa.py"
        @{release = $lab; evidence = $proof} | ConvertTo-Json | Set-Content "$site/marvin-qa-paths.json" -Encoding utf8NoBOM
        'import marvin_update_qa' | Set-Content "$site/update_qa.pth" -Encoding ascii
        if ($n -eq 3) {
            Add-Content "$site/marvin/runtime.py" '(Path(os.environ["MARVIN_QA_RELEASES"]) / "control" / "offline").touch()'
            Add-Content "$site/marvin/runtime.py" 'raise RuntimeError("QA: intentional candidate startup failure")'
        }
        & ./packaging/windows-installer.ps1 -Bundle $bundle -Version $version -Destination $release -PublicKey $key
        & $python tests/release_history_fixture.py $lab $version $bundleRevision
        & $python packaging/update-manifest.py $release $version $bundleRevision "$release/release-notes-v1.json"
        New-Item -ItemType File -Path (Join-Path $lab "$version.ready") | Out-Null
        Write-Output "QA_FIXTURE version=$version revision=$bundleRevision"
    }
} catch {
    $_.Exception.Message | Set-Content -LiteralPath (Join-Path $lab 'fixtures-failed.txt')
    throw
} finally {
    Remove-Item Env:MARVIN_SIGNING_KEY -ErrorAction SilentlyContinue
}
