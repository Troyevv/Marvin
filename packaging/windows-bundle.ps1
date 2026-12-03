param(
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Revision
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

if ((git rev-parse HEAD) -cne $Revision -or $Revision -cnotmatch '^[0-9a-f]{40}$') {
    throw 'Bundle revision does not match the checkout'
}
if (Test-Path -LiteralPath $Destination) { throw "Destination already exists: $Destination" }

$build = Join-Path $env:RUNNER_TEMP "marvin-build-$([guid]::NewGuid())"
$install = Join-Path $build 'cpython'
$runtime = Join-Path $Destination 'python'
try {
    New-Item -ItemType Directory -Path $build, $Destination | Out-Null
    uv python install 3.12.14 --install-dir $install
    $source = Join-Path $install 'cpython-3.12.14-windows-x86_64-none'
    if (!(Test-Path "$source/pythonw.exe")) { throw 'CPython x64 was not installed' }
    Copy-Item -LiteralPath $source -Destination $runtime -Recurse
    $python = Join-Path $runtime 'python.exe'

    $requirements = Join-Path $build 'requirements.txt'
    uv export --locked --no-dev --no-emit-project --quiet -o $requirements
    uv pip install --python $python --break-system-packages --require-hashes -r $requirements
    # Edits and untracked profile files in the build account never enter the wheel.
    $clean = Join-Path $build 'source'
    $projectArchive = Join-Path $build 'source.zip'
    git archive --format=zip "--output=$projectArchive" $Revision -- src/marvin docs/design/r1.4/identity/approved pyproject.toml
    Expand-Archive -LiteralPath $projectArchive -DestinationPath $clean
    uv build $clean --wheel --out-dir "$build/wheel"
    $wheel = (Get-ChildItem "$build/wheel" -Filter '*.whl').FullName
    & $python -I packaging/check-wheel.py $wheel $clean
    uv pip install --python $python --break-system-packages --no-deps $wheel
    $site = & $python -I -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    $Version | Set-Content -LiteralPath "$site/marvin/VERSION.txt" -Encoding ascii

    cmake -S packaging/launcher -B "$build/launcher" -A x64 "-DMARVIN_VERSION=$Version"
    cmake --build "$build/launcher" --config Release
    cmake --install "$build/launcher" --config Release --prefix $Destination
    if (!(Test-Path "$runtime/msvcp140.dll")) { throw 'MSVC redistributable runtime is missing' }
    Copy-Item LICENSE $Destination
    $Revision | Set-Content -LiteralPath "$Destination/REVISION.txt" -Encoding ascii
    $Version | Set-Content -LiteralPath "$Destination/VERSION.txt" -Encoding ascii
} finally {
    if (Test-Path -LiteralPath $build) { Remove-Item -LiteralPath $build -Recurse -Force }
}
