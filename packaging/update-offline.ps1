# Only the disposable Windows acceptance runner uses this rule group.
param([Parameter(Mandatory)][string]$Transaction, [Parameter(Mandatory)][string]$LocalAppData, [switch]$Remove)
$ErrorActionPreference = 'Stop'
$group = "Marvin QA offline $(Split-Path -Leaf $Transaction)"
if ($Remove) {
    Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    return
}
$root = Join-Path $LocalAppData 'MarvinApp'
$paths = @("$root/Update.exe", "$Transaction/old-update.exe", "$Transaction/new-update.exe")
foreach ($bundle in @("$root/current", "$Transaction/runner")) {
    $paths += @("$bundle/Marvin.exe", "$bundle/python/python.exe", "$bundle/python/pythonw.exe")
}
foreach ($path in $paths) {
    $exe = [IO.Path]::GetFullPath($path)
    New-NetFirewallRule -DisplayName "$group $exe" -Group $group -Program $exe -Direction Outbound -Action Block -Profile Any | Out-Null
}
