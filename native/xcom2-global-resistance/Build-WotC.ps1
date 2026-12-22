# Windows PowerShell 5.1. All build output stays in a new disposable directory.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Sdk,
    [Parameter(Mandatory)][string]$Highlander,
    [Parameter(Mandatory)][string]$Work
)
$ErrorActionPreference = 'Stop'
$mod = 'MarvinGlobalResistance'
$src = Join-Path $PSScriptRoot $mod
$Sdk = (Resolve-Path -LiteralPath $Sdk).Path
$Highlander = (Resolve-Path -LiteralPath $Highlander).Path
$Work = [IO.Path]::GetFullPath($Work)
if ($Work -notmatch '^[A-Za-z]:\\[A-Za-z0-9_\\.-]+$' -or (Test-Path -LiteralPath $Work)) {
    throw 'Select a new local build directory with a short ASCII path without spaces.'
}
foreach ($root in @($Sdk, $Highlander, $src)) {
    if ($Work.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Nested work directory' }
}
foreach ($file in @("$Sdk\Binaries\Win64\XComGame.com","$Sdk\XComGame\Script\Manifest.txt",
                    "$Sdk\Development\SrcOrig\XComGame\Classes\XComGameState.uc",
                    "$Highlander\Src\XComGame\Classes\CHEventListenerTemplate.uc",
                    "$src\Config\XComEditor.ini")) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file" }
}

New-Item -ItemType Directory -Path $Work | Out-Null
$dev = "$Work\SDK"
$stage = "$dev\XComGame\Mods\$mod"
$package = "$dev\XComGame\Script\$mod.u"
robocopy.exe $Sdk $dev /E /XJ /R:0 /W:0 /NFL /NDL /NJH /NP /XD Src Script Logs Mods
if ($LASTEXITCODE -ge 8) { throw 'SDK copy failed' }
New-Item -ItemType Directory -Path "$dev\XComGame\Script","$stage\Script" | Out-Null
Copy-Item "$Sdk\XComGame\Script\Manifest.txt" "$dev\XComGame\Script\"
Copy-Item "$dev\Development\SrcOrig" "$dev\Development\Src" -Recurse
Copy-Item "$Highlander\Src\*" "$dev\Development\Src\" -Recurse -Force
Copy-Item "$src\Config","$src\Src" $stage -Recurse
# The WotC compiler can miss struct declarations in LF-only .uc files.
# Normalize only the disposable copies, including sources fetched from GitHub.
Get-ChildItem "$stage\Src","$stage\Config" -Recurse -File | Where-Object {
    $_.Extension -in '.uc','.ini'
} | ForEach-Object {
    $content = [IO.File]::ReadAllText($_.FullName)
    [IO.File]::WriteAllText($_.FullName, ($content -replace '\r?\n', [Environment]::NewLine))
}
Copy-Item "$stage\Src\*" "$dev\Development\Src\" -Recurse -Force
Set-Content -Encoding ASCII "$stage\$mod.XComMod" -Value @(
    '[mod]','publishedFileId=0','Title=Global Resistance - Stage 2',
    'Description=Global regional war for WotC','RequiresXPACK=true'
)

Push-Location "$dev\Binaries\Win64"
try {
    & .\XComGame.com make -nopause -unattended -nohomedir > "$Work\base.log"
    if ($LASTEXITCODE -ne 0 -or !(Test-Path "$dev\XComGame\Script\XComGame.u")) {
        throw "Base build failed. See $Work\base.log"
    }
    & .\XComGame.com make -nopause -unattended -nohomedir -mods $mod $stage > "$Work\mod.log"
    if ($LASTEXITCODE -ne 0 -or !(Test-Path $package) -or !(Get-Item $package).Length) {
        throw "Mod build failed or package missing. See $Work\mod.log"
    }
} finally {
    Pop-Location
}

$out = "$Work\TestProfile\XComGame\Mods\$mod"
New-Item -ItemType Directory -Path "$out\Script" | Out-Null
Copy-Item "$stage\Config" $out -Recurse
Copy-Item "$src\Localization" $out -Recurse
Get-ChildItem "$out\Localization" -File | ForEach-Object {
    $text = [IO.File]::ReadAllText($_.FullName)
    [IO.File]::WriteAllText($_.FullName, ($text -replace "\r?\n", [Environment]::NewLine), [Text.Encoding]::Unicode)
}
Copy-Item "$stage\$mod.XComMod" $out
Copy-Item $package "$out\Script\"
Compress-Archive -LiteralPath $out -DestinationPath "$Work\$mod.zip"
Get-FileHash "$out\Script\$mod.u","$Work\$mod.zip","$Highlander\CookedPCConsole\XComGame.upk"
