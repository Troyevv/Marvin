# Read-only WotC trace check. Supply files in chronological order, once each.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string[]]$Log,
    [Parameter(Mandatory)][ValidateRange(1,2147483647)][int]$Conflict,
    [switch]$DeploymentOnly
)
$ErrorActionPreference = 'Stop'
$phase = 'strategy'
$members = @{}
$objects = @{}
$counts = @(0,0)
foreach ($file in $Log) {
    foreach ($line in (Get-Content -LiteralPath $file -Encoding UTF8)) {
        if ($line -notmatch 'MarvinGlobalResistance: MARVIN_GR_(\w+) (.+)$') { continue }
        $kind = $Matches[1]
        $payload = $Matches[2]
        if ($kind -eq 'V1') {
            $frame = $payload | ConvertFrom-Json
            if ($phase -eq 'strategy') {
                $before = $frame
            } elseif ($phase -eq 'return') {
                if ($frame.campaign -ne $before.campaign -or $frame.step -ne $before.step) {
                    throw 'Missing immediate post-mission snapshot'
                }
                $region = $frame.regions | Where-Object region -eq $front.region
                if (!$region -or $region.conflict -ne $remaining -or
                    ($remaining -eq 0 -and $region.last_conflict -ne $Conflict)) {
                    throw 'Conflict did not reconcile'
                }
                foreach ($side in 'resistance','advent') {
                    $a = $front.$side
                    $b = $region.$side
                    if ($b.id -ne $a.id -or $b.strength -ne $survivors[$side] -or
                        $b.losses - $a.losses -ne $a.strength - $b.strength -or
                        $b.experience -le $a.experience -or $b.recruits -ne $a.recruits) {
                        throw "Unbalanced transfer for $side"
                    }
                    "$side survivors=$($b.strength) losses=$($b.losses-$a.losses) xp=$($b.experience-$a.experience)"
                }
                $phase = 'done'
            }
            continue
        }
        $v = $payload -split '\s+'
        if ($v[0] -ne "$Conflict") { continue }
        switch ($kind) {
            'DEPART' {
                if ($phase -ne 'strategy' -or !$before) { throw 'Duplicate launch or no baseline' }
                $front = $before.regions | Where-Object conflict -eq $Conflict
                if (!$front -or $front.round -ne $v[1] -or $front.resistance.strength -ne $v[2] -or
                    $front.advent.strength -ne $v[3]) { throw 'Departure differs from strategy' }
                $phase = 'spawning'
            }
            'UNIT' {
                if ($phase -ne 'spawning' -or $v.Count -ne 8) { throw 'Unexpected tactical unit' }
                $key = "$($v[1])/$($v[2])"
                if ($members.ContainsKey($key) -or $objects.ContainsKey($v[3])) { throw 'Duplicate member' }
                $members[$key] = $true
                $objects[$v[3]] = $true
                $rifle = if ($before.magnetic) { 'MilitiaRifle_MG' } else { 'MilitiaRifle_CV' }
                if ($front.resistance.id -eq $v[1] -and $v[4] -eq '64' -and $v[5] -eq $rifle) {
                    $counts[0]++
                } elseif ($front.advent.id -eq $v[1] -and $v[4] -eq '16' -and $v[5] -eq 'AdvTrooperM1_WPN') {
                    $counts[1]++
                } else { throw "Team or loadout mismatch for $key" }
            }
            'BOUND' {
                if ($phase -ne 'spawning' -or $counts[0] -ne $front.resistance.strength -or
                    $counts[1] -ne $front.advent.strength -or $members.Count -ne $v[1] -or
                    $members.Count -ne $v[2]) { throw 'Incomplete roster' }
                "Conflict $Conflict step=$($before.step) forces=$($counts -join '/') weapon=$rifle"
                $phase = 'battle'
            }
            'REJECTED' { throw 'Transfer rejected by game' }
            'RETURN' {
                if ($phase -ne 'battle' -or $v.Count -lt 6) { throw 'Duplicate or invalid return' }
                # Localized native booleans can be mangled in the ANSI log.
                $survivors = @{resistance=[int]$v[-3]; advent=[int]$v[-2]}
                $remaining = [int]$v[-1]
                $expected = if ($survivors.resistance -gt 0 -and $survivors.advent -gt 0) { $Conflict } else { 0 }
                if ($remaining -ne $expected) { throw 'Unexpected resolution' }
                $phase = 'return'
            }
        }
    }
}
if ($phase -eq 'done') { 'Return and immediate snapshot matched' }
elseif ($DeploymentOnly -and $phase -eq 'battle') { 'Deployment only. Return not checked.' }
else { throw "Incomplete trace at phase $phase" }
