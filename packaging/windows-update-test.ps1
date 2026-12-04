$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$revision = git rev-parse HEAD
$lab = Join-Path $env:RUNNER_TEMP 'update-lab'
$proof = Join-Path $env:RUNNER_TEMP 'update-evidence'
New-Item -Type Directory $lab,$proof | Out-Null
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$env:MARVIN_QA_RELEASES = $lab
$env:MARVIN_QA_EVIDENCE = $proof
$env:QT_QUICK_BACKEND = 'software'
$env:PYTHONUTF8 = '1'
$env:MARVIN_SIGNING_KEY = & $python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
$key = & $python -c "import os,base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;print(base64.b64encode(K.from_private_bytes(base64.b64decode(os.environ['MARVIN_SIGNING_KEY'])).public_key().public_bytes_raw()).decode())"
foreach ($n in 1..5) {
    $version = @('v0.1.0-preview.31', 'v0.1.0', 'v0.1.1-preview.1', 'v0.1.1-preview.2', 'v0.1.2')[$n-1]
    $engineVersion = if ($n -in @(2, 5)) { '1.2.158' } else { '1.2.161' }
    $bundle = Join-Path $lab "bundle-$n"
    $release = Join-Path $lab $version
    $bundleRevision = $revision
    if ($n -eq 1) {
        $zip = Join-Path $lab 'preview31.zip'
        Invoke-WebRequest "https://github.com/Troyevv/Marvin/releases/download/$version/Marvin-$version-Windows-x64.zip" -OutFile $zip
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ine '29ade686c33ef4eb1b3f4d5455872a0175b08a522e60371e7155d07611ec31f7') {
            throw 'Unexpected preview.31 release bundle'
        }
        New-Item -Type Directory $bundle | Out-Null
        tar.exe -xf $zip -C $bundle
        $bundleRevision = (Get-Content "$bundle/REVISION.txt" -Raw).Trim()
    } else {
        & ./packaging/windows-bundle.ps1 -Version $version -Revision $revision -Destination $bundle -VelopackVersion $engineVersion
    }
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
    & $python tests/release_history_fixture.py $lab $version $bundleRevision
    & $python packaging/update-manifest.py $release $version $bundleRevision "$release/release-notes-v1.json"
    Remove-Item -Recurse -Force $bundle
}
Remove-Item Env:MARVIN_SIGNING_KEY
& $python packaging/update-cycle.py
# Supplement the native desktop captures on hosted VMs with a 1024px monitor.
$env:QT_QPA_PLATFORM = 'offscreen'
& $python packaging/update-layout.py
