param(
    [Parameter(Mandatory)][string]$Bundle,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory)][string]$PublicKey,
    [ValidateSet("1.2.158", "1.2.161")][string]$VelopackVersion = "1.2.161"
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if ([Convert]::FromBase64String($PublicKey).Length -ne 32) { throw "Invalid Ed25519 public key" }
$tools = Join-Path $env:RUNNER_TEMP "marvin-vpk-$VelopackVersion"
if (!(Test-Path "$tools/vpk.exe")) { dotnet tool install vpk --version $VelopackVersion --tool-path $tools }
$PublicKey | Set-Content "$Bundle/update-key.txt" -Encoding ascii
$channel = if ($Version -match '-preview\.') { 'preview' } else { 'stable' }
& "$tools/vpk.exe" pack --runtime win-x64 --noPortable --packId MarvinApp --packTitle Marvin --packAuthors Marvin --packVersion $Version.TrimStart('v') --packDir $Bundle --mainExe Marvin.exe --channel $channel --delta None --outputDir $Destination --icon "$PSScriptRoot/../src/marvin/ui/art/marvin.ico"
