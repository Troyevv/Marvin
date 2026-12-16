# Read-only GPU counters for explicitly identified audit processes.
param(
    [Parameter(Mandatory=$true)][string]$ProcessIds,
    [Parameter(Mandatory=$true)][string]$OutputPath,
    [ValidateRange(2, 86400)][int]$Seconds = 60
)
$ErrorActionPreference = 'Stop'
$targets = @($ProcessIds.Split(',') | ForEach-Object { [int]$_ })
# No transcript or other processes' samples are persisted.
$writer = [System.IO.StreamWriter]::new($OutputPath, $false, [System.Text.UTF8Encoding]::new($false))
try {
    $counters = @('\GPU Engine(*)\Utilization Percentage',
                  '\GPU Process Memory(*)\Dedicated Usage',
                  '\GPU Process Memory(*)\Shared Usage')
    $sampleCount = 0
    $counterErrors = @()
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    # Wildcard instances can disappear between enumeration and sampling. Keep
    # valid samples, reject nonzero per-sample Status; never replace them by 0.
    # Bound elapsed time, not just sample count: counter enumeration also costs
    # time. A labelled break exits the pipeline without losing the final record.
    :sampling for ($once = 0; $once -lt 1; $once++) {
        Get-Counter -Counter $counters -SampleInterval 1 -MaxSamples $Seconds -ErrorAction SilentlyContinue -ErrorVariable +counterErrors | ForEach-Object {
            $sampleCount++
            $set = $_
            foreach ($target in $targets) {
                $own = @($set.CounterSamples | Where-Object {
                    $_.InstanceName -match "^pid_${target}_" -and $_.Status -eq 0
                })
                $engines = @($own | Where-Object { $_.Path -like '*\utilization percentage' })
                $dedicated = @($own | Where-Object { $_.Path -like '*\dedicated usage' })
                $shared = @($own | Where-Object { $_.Path -like '*\shared usage' })
                $row = [ordered]@{
                    timestamp = $set.Timestamp.ToUniversalTime().ToString('o')
                    pid = $target
                    engine_count = $engines.Count
                    # Sum can exceed 100 across independent engines; not whole-GPU load.
                    engine_sum_percent = $(if ($engines.Count) { ($engines | Measure-Object CookedValue -Sum).Sum } else { $null })
                    engine_max_percent = $(if ($engines.Count) { ($engines | Measure-Object CookedValue -Maximum).Maximum } else { $null })
                    dedicated_bytes = $(if ($dedicated.Count) { ($dedicated | Measure-Object CookedValue -Sum).Sum } else { $null })
                    shared_bytes = $(if ($shared.Count) { ($shared | Measure-Object CookedValue -Sum).Sum } else { $null })
                }
                $writer.WriteLine(($row | ConvertTo-Json -Compress))
            }
            $writer.Flush()
            if ($clock.Elapsed.TotalSeconds -ge $Seconds) { break sampling }
        }
    }
    if (!$sampleCount) { throw 'No GPU counter sample sets were returned' }
    $writer.WriteLine((@{completed=$true; sample_sets=$sampleCount;
                        elapsed_seconds=$clock.Elapsed.TotalSeconds;
                        counter_warning_count=$counterErrors.Count} | ConvertTo-Json -Compress))
} catch {
    $writer.WriteLine((@{error=$_.Exception.Message} | ConvertTo-Json -Compress))
    throw
} finally {
    $writer.Dispose()
}
