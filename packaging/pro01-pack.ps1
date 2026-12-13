# Diagnostic branch only. No publish, no production key.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:GITHUB_REF -ne 'refs/heads/qa/166-stability') { throw 'Wrong lab' }
$env:UV_LINK_MODE = 'copy'
$proof = Join-Path $env:RUNNER_TEMP 'pro01-input'
$python = (Resolve-Path .venv/Scripts/python.exe).Path
New-Item -ItemType Directory $proof | Out-Null
$secret = & $python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
$env:MARVIN_SIGNING_KEY = $secret
$key = & $python -c "import os,base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;print(base64.b64encode(K.from_private_bytes(base64.b64decode(os.environ['MARVIN_SIGNING_KEY'])).public_key().public_bytes_raw()).decode())"
Remove-Item Env:MARVIN_SIGNING_KEY

foreach ($arm in 'instrumented','target') {
    $isTarget = $arm -eq 'target'
    $repo = if ($isTarget) { 'instrumented' } else { $arm }
    $version = if ($isTarget) { 'v0.1.2' } else { 'v0.1.0' }
    $bundle = Join-Path $env:RUNNER_TEMP "bundle-$arm"
    $dest = Join-Path $env:RUNNER_TEMP "installer-$arm"
    Push-Location $repo
    $rev = git rev-parse HEAD
    Write-Host "$arm $version $rev"
    & ./packaging/windows-bundle.ps1 -Version $version -Revision $rev -Destination $bundle
    $site = & "$bundle/python/python.exe" -I -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    # Keep the production journal, window, viewer and worker intact. Only the
    # test feed and existing QA panel buttons are enabled in this hosted VM.
    $hook = Get-Content packaging/update-qa-hook.py -Raw -Encoding utf8
    $hook = $hook.Replace('shell_busy = getattr(panel, "defer_update_panel", None)', 'shell_busy = None')
    $hook = $hook.Replace('self.window.resize(1920, 1080)', 'self.window.resize(960, 680)')
    $hook = $hook.Replace('                button.click()', '                (lab / "qa-button-ns").write_text(str(time.monotonic_ns()))' + "`n" + '                button.click()')
    $hook = $hook.Replace('self.preference("assistant", theme)', 'self.preference("assistant", os.environ.get("QA_THEME", theme))')
    # Manual acceptance uses just the release transport. No scripted UI or fault injection.
    $hook = $hook.Replace('    def visible(item, name):', '    if os.environ.get("GITHUB_ACTIONS") != "true": return' + "`n" + '    def visible(item, name):')
    $hook | Set-Content "$site/marvin_update_qa.py" -Encoding utf8NoBOM
    'import os; os.environ.get("MARVIN_QA_RELEASES") and os.environ.get("MARVIN_QA_EVIDENCE") and __import__("marvin_update_qa")' | Set-Content "$site/update_qa.pth" -Encoding ascii
    & ./packaging/windows-installer.ps1 -Bundle $bundle -Version $version -Destination $dest -PublicKey $key
    $out = Join-Path $proof $arm
    New-Item -Type Directory $out | Out-Null
    if (!$isTarget) {
        Copy-Item "$dest/*-Setup.exe" $out
        & $python -c "import sys;sys.path.insert(0,'tests');import release_history_fixture as f; f.VERSIONS=['v0.1.0'];f.build(f.Path(sys.argv[1]),'v0.1.0',sys.argv[2])" $out $rev
        $env:MARVIN_SIGNING_KEY = $secret
        & $python packaging/update-manifest.py $dest $version $rev "$out/v0.1.0/release-notes-v1.json"
        Remove-Item Env:MARVIN_SIGNING_KEY
        Copy-Item "$dest/release-notes-v1.json*" $out
    } else {
        Copy-Item "$dest/*-full.nupkg" $out
        # A single signed target for both installed revisions. The two
        # local starting histories have their own signed documents.
        & $python -c "import sys;sys.path.insert(0,'tests');import release_history_fixture as f; f.VERSIONS=['v0.1.2'];f.build(f.Path(sys.argv[1]),'v0.1.2',sys.argv[2])" $proof $rev
        Copy-Item "$proof/v0.1.2/release-notes-v1.json" $out
        $env:MARVIN_SIGNING_KEY = $secret
        & $python packaging/update-manifest.py $out $version $rev "$out/release-notes-v1.json"
        Remove-Item Env:MARVIN_SIGNING_KEY
        # Standalone observer uses the same pinned x64 Python and Qt as Setup.
        uv pip install --python "$bundle/python/python.exe" --target "$bundle/observer" --no-deps pillow==13.0.0
        tar.exe -a -cf "$proof/observer.zip" -C $bundle python observer
    }
    Pop-Location
    foreach ($file in Get-ChildItem $out -File) { Write-Host $file.Name (Get-FileHash $file).Hash }
}

$manual = Join-Path $proof manual
New-Item -ItemType Directory "$manual/feed/control","$manual/feed/v0.1.0" | Out-Null
Copy-Item "$proof/instrumented/*-Setup.exe" "$manual/Setup.exe"
Copy-Item "$proof/instrumented/*.json*" "$manual/feed/v0.1.0"
Copy-Item "$proof/target" "$manual/feed/v0.1.2" -Recurse
'v0.1.2' | Set-Content "$manual/feed/control/offer" -NoNewline -Encoding ascii
Copy-Item packaging/owner-179.cmd "$manual/Start.cmd"
Copy-Item packaging/owner-179.txt "$manual/README.txt"
