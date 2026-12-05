param(
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Revision,
    [ValidateSet("1.2.158", "1.2.161")][string]$VelopackVersion = "1.2.161"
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
    git archive --format=zip "--output=$projectArchive" $Revision -- src/marvin native/system-sensors native/system-directory-scan packaging/directory-scan-wheel.py docs/design/r1.4/identity/approved pyproject.toml
    Expand-Archive -LiteralPath $projectArchive -DestinationPath $clean
    uv build $clean --wheel --out-dir "$build/wheel"
    $wheel = (Get-ChildItem "$build/wheel" -Filter '*.whl').FullName
    & $python -I packaging/check-wheel.py $wheel $clean
    uv pip install --python $python --break-system-packages --no-deps $wheel
    $site = & $python -I -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    $Version | Set-Content -LiteralPath "$site/marvin/VERSION.txt" -Encoding ascii

    $sensors = Join-Path $clean 'native/system-sensors'
    $hostFiles = Join-Path $build 'sensor-host'
    dotnet restore "$sensors/MarvinSystemSensors.csproj" --locked-mode
    dotnet build "$sensors/MarvinSystemSensors.csproj" -c Release --no-restore -o $hostFiles
    $driver = Join-Path $hostFiles 'PawnIO_setup.exe'
    Invoke-WebRequest 'https://github.com/namazso/PawnIO.Setup/releases/download/2.2.0/PawnIO_setup.exe' -OutFile $driver
    if ((Get-FileHash $driver).Hash -ine '1f519a22e47187f70a1379a48ca604981c4fcf694f4e65b734aaa74a9fba3032' -or
        (Get-AuthenticodeSignature $driver).Status -ne 'Valid') { throw 'Unexpected PawnIO setup signature or digest' }
    & $python -I "$sensors/build_package.py" $hostFiles "$site/marvin/system/components" "$sensors/obj/project.assets.json"

    # Windows Installer finalises compound storage when the builder process releases its handles.
    $sensorMsi = Get-Item -LiteralPath "$site/marvin/system/components/MarvinSystemSensors.msi"
    $sensorDigest = (Get-FileHash -LiteralPath $sensorMsi.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "SIZE = $($sensorMsi.Length)`nSHA256 = '$sensorDigest'" | Set-Content -LiteralPath "$site/marvin/system/_sensor_digest.py" -Encoding ascii

    $sdk = Join-Path $build 'velopack'
    $sdkArchive = "$sdk.zip"
    $sdkHashes = @{
        '1.2.161' = '31de8f2cf05a47bd5328a9f98b0c41aec1582156f6075f1058b26941f7f17c20'
        '1.2.158' = '63438c5d87b01d93853d0259a0d86eefccea8347914bd84fb58edbb5a71e05da'
    }
    Invoke-WebRequest "https://github.com/velopack/velopack/releases/download/$VelopackVersion/velopack_libc_$VelopackVersion.zip" -OutFile $sdkArchive
    if ((Get-FileHash $sdkArchive -Algorithm SHA256).Hash -ine $sdkHashes[$VelopackVersion]) {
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
