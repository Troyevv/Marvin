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
    uv build --wheel --out-dir "$build/wheel"
    $wheel = (Get-ChildItem "$build/wheel" -Filter '*.whl').FullName
    uv pip install --python $python --break-system-packages --no-deps $wheel
    $site = & $python -I -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    $Version | Set-Content -LiteralPath "$site/marvin/VERSION.txt" -Encoding ascii

    $sdk = Join-Path $build 'velopack'
    $sdkArchive = "$sdk.zip"
    Invoke-WebRequest 'https://github.com/velopack/velopack/releases/download/1.2.161/velopack_libc_1.2.161.zip' -OutFile $sdkArchive
    if ((Get-FileHash $sdkArchive -Algorithm SHA256).Hash -ine '31de8f2cf05a47bd5328a9f98b0c41aec1582156f6075f1058b26941f7f17c20') {
        throw 'Unexpected Velopack SDK digest'
    }
    Expand-Archive -LiteralPath $sdkArchive -DestinationPath $sdk
    cmake -S packaging/launcher -B "$build/launcher" -A x64 "-DMARVIN_VERSION=$Version" "-DVELOPACK_SDK=$sdk"
    cmake --build "$build/launcher" --config Release
    cmake --install "$build/launcher" --config Release --prefix $Destination
    if (!(Test-Path "$runtime/msvcp140.dll")) { throw 'MSVC redistributable runtime is missing' }
    Copy-Item LICENSE $Destination
    $Revision | Set-Content -LiteralPath "$Destination/REVISION.txt" -Encoding ascii
    $Version | Set-Content -LiteralPath "$Destination/VERSION.txt" -Encoding ascii
} finally {
    if (Test-Path -LiteralPath $build) { Remove-Item -LiteralPath $build -Recurse -Force }
}
