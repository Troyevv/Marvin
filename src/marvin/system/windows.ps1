# Trusted local queries. No script or command text is accepted from the client.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($row) {
    $row.observed_at = [DateTime]::UtcNow.ToString('o')
    [Console]::WriteLine((ConvertTo-Json -Compress -Depth 5 -InputObject $row))
}
function Issue($code) { [Console]::WriteLine((ConvertTo-Json -Compress @{issue=$code})) }
function Metric($name, $value, $unit) {
    $reason = if ($null -eq $value) {'not_reported'} else {$null}
    return @{name=$name; value=$value; unit=$unit; reason=$reason}
}
function Stamp($value) {
    if ($null -ne $value) { return $value.ToUniversalTime().ToString('o') }
}
function ReportFailure($record) {
    $code = '0x{0:X8}' -f $record.Exception.HResult
    $status = [string]$record.Exception.StatusCode
    if ($code -in '0x8004100E','0x80041010','0x80041003','0x80070005') {
        $status = @{'0x8004100E'='InvalidNamespace'; '0x80041010'='InvalidClass';
                    '0x80041003'='AccessDenied'; '0x80070005'='AccessDenied'}[$code]
    }
    $reason = switch ($status) {
        'InvalidNamespace' { 'namespace_missing' }
        'InvalidClass' { 'class_missing' }
        'AccessDenied' { 'access_denied' }
        'NotSupported' { 'unsupported' }
        default { Failure $record }
    }
    [Console]::WriteLine((ConvertTo-Json -Compress @{issue=$reason; native_code=$code}))
}
function Failure($record) {
    if ($record.CategoryInfo.Category -in 'PermissionDenied','SecurityError' -or
        $record.Exception -is [UnauthorizedAccessException] -or $record.Exception.HResult -eq -2147024891) { return 'access_denied' }
    return 'source_unavailable'
}
function Applications($hive, $view) {
    $options = ConvertFrom-Json $env:MARVIN_DIAGNOSTIC_FILTER
    $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey($hive, $view)
    try {
        $root = $base.OpenSubKey('SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')
        if (!$root) { return }
        try {
            foreach ($key in $root.GetSubKeyNames()) {
                $app = $null
                try {
                    $app = $root.OpenSubKey($key)
                    if (!$app) { Issue 'source_unavailable'; continue }
                    $name = $app.GetValue('DisplayName')
                    if ($name) {
                        $row = @{kind='application';name=$name;version=$app.GetValue('DisplayVersion');publisher=$app.GetValue('Publisher')}
                        if ($options.control_targets -eq $true) { $row.registry_key = $key }
                        Emit $row
                    }
                } catch { ReportFailure $_ }
                finally { if ($app) { $app.Dispose() } }
            }
        } finally { $root.Dispose() }
    } finally { $base.Dispose() }
}
try {
    switch -Regex ($env:MARVIN_DIAGNOSTIC_SOURCE) {
        '^os$' {
            Get-CimInstance Win32_OperatingSystem -Property Caption,Version,LastBootUpTime | ForEach-Object {
                $uptime = if ($_.LastBootUpTime) { ((Get-Date) - $_.LastBootUpTime).TotalSeconds }
                Emit @{kind='os';name=$_.Caption;version=$_.Version;metrics=@((Metric uptime $uptime seconds))}
            }
        }
        '^computer$' {
            Get-CimInstance Win32_ComputerSystem -Property Manufacturer,Model | ForEach-Object {
                Emit @{kind='computer';name=$_.Model;manufacturer=$_.Manufacturer}
            }
        }
        '^processor$' {
            Get-CimInstance Win32_Processor -Property Name,Manufacturer,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed | ForEach-Object {
                Emit @{kind='cpu';name=$_.Name;manufacturer=$_.Manufacturer;metrics=@(
                    (Metric cores $_.NumberOfCores count)
                    (Metric logical_processors $_.NumberOfLogicalProcessors count)
                    (Metric clock $_.MaxClockSpeed MHz))}
            }
        }
        '^display$' {
            Get-CimInstance Win32_VideoController -Property Name,DriverVersion | ForEach-Object {
                Emit @{kind='graphics';name=$_.Name;version=$_.DriverVersion}
            }
        }
        '^gpu_engine$' {
            Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Property Name,UtilizationPercentage | ForEach-Object {
                if ($_.Name -ne '_Total') {
                    Emit @{kind='graphics';name=$_.Name;metrics=@((Metric gpu_load $_.UtilizationPercentage percent))}
                }
            }
        }
        '^gpu_memory$' {
            Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -Property Name,DedicatedUsage | ForEach-Object {
                if ($_.Name -ne '_Total') {
                    Emit @{kind='graphics';name=$_.Name;metrics=@((Metric vram_used $_.DedicatedUsage bytes))}
                }
            }
        }
        '^physical$' {
            $numbers = @{}
            try {
                foreach ($d in Get-Disk) {
                    if ($d.UniqueId) { $numbers[$d.UniqueId] = @($numbers[$d.UniqueId] | Where-Object { $null -ne $_ }) + $d.Number }
                }
            } catch { ReportFailure $_ }
            Get-PhysicalDisk | ForEach-Object {
                $health = [string]$_.HealthStatus
                $reason = $null
                if ($health -notin 'Healthy','Warning','Unhealthy') { $health=$null; $reason='not_reported' }
                $number = if ($_.UniqueId -and $numbers.ContainsKey($_.UniqueId) -and $numbers[$_.UniqueId].Count -eq 1) { $numbers[$_.UniqueId][0] }
                Emit @{kind='disk';disk_number=$number;device_id=$_.UniqueId;name=$_.FriendlyName;health=$health;health_reason=$reason;metrics=@((Metric capacity $_.Size bytes))}
            }
        }
        '^reliability$' {
            Get-PhysicalDisk | ForEach-Object {
                $disk = $_
                try {
                    $counter = $disk | Get-StorageReliabilityCounter
                    $temperature = if ($counter.Temperature -gt 0) { $counter.Temperature }
                    Emit @{kind='disk';name=$disk.FriendlyName;device_id=$disk.UniqueId;metrics=@(
                        (Metric temperature $temperature celsius)
                        (Metric wear $counter.Wear percent)
                        (Metric power_on $counter.PowerOnHours hours)
                        (Metric read_uncorrected $counter.ReadErrorsUncorrected count)
                        (Metric write_uncorrected $counter.WriteErrorsUncorrected count))}
                } catch {
                    ReportFailure $_
                    $reason = Failure $_
                    Emit @{kind='disk';name=$disk.FriendlyName;device_id=$disk.UniqueId;metrics=@(
                        @{name='wear';value=$null;unit='percent';reason=$reason})}
                }
            }
        }
        '^volumes$' {
            $partitions = @{}
            try {
                foreach ($part in Get-Partition -WarningAction SilentlyContinue) {
                    foreach ($mount in $part.AccessPaths) { if ($mount) { $partitions[$mount] = $part } }
                    if ($part.DriveLetter) { $partitions[("$($part.DriveLetter):")] = $part }
                }
            } catch { ReportFailure $_ }
            Get-Volume | ForEach-Object {
                $letter = $null
                if ([string]$_.DriveLetter -match '^[A-Za-z]$') { $letter = "$($_.DriveLetter):".ToUpperInvariant() }
                $name = if ($letter) { $letter } elseif ($_.Path) { [string]$_.Path } else { [string]$_.UniqueId }
                $part = $partitions[$name]
                if (!$part -and $_.Path) { $part = $partitions[$_.Path] }
                $role = 'unknown'
                if ($part) {
                    $gpt = ([string]$part.GptType).Trim('{}').ToLowerInvariant()
                    if ($gpt -eq 'de94bba4-06d1-4d40-a16a-bfd50179d6ac' -or $part.MbrType -eq 39 -or $part.Type -eq 'Recovery') { $role = 'recovery' }
                    elseif ($part.IsSystem -and !$part.IsBoot -or $part.IsHidden -or $gpt -in @('c12a7328-f81f-11d2-ba4b-00a0c93ec93b','e3c9e316-0b5c-4db8-817d-f92df00215ae')) { $role = 'service' }
                    elseif ($part.IsBoot -or ($letter -and $letter -eq $env:SystemDrive)) { $role = 'system' }
                    elseif ($letter -and ($part.Type -in @('Basic','IFS','FAT32','FAT16') -or $gpt -eq 'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7')) { $role = 'user' }
                } elseif ($letter -and $letter -eq $env:SystemDrive) { $role = 'system' }
                Emit @{kind='volume';disk_number=$part.DiskNumber;device_id=$_.UniqueId;name=$name;filesystem=$_.FileSystem;drive_letter=$letter;volume_role=$role;metrics=@(
                    (Metric capacity $_.Size bytes)
                    (Metric free $_.SizeRemaining bytes))}
            }
        }
        '^process$' {
            Get-CimInstance Win32_Process -Property Name,ProcessId,CreationDate,WorkingSetSize,KernelModeTime,UserModeTime | ForEach-Object {
                $kernel = if ($null -ne $_.KernelModeTime) { $_.KernelModeTime / 10000000 }
                $user = if ($null -ne $_.UserModeTime) { $_.UserModeTime / 10000000 }
                Emit @{kind='process';name=$_.Name;pid=$_.ProcessId;created_at=(Stamp $_.CreationDate);metrics=@(
                    (Metric working_set $_.WorkingSetSize bytes)
                    (Metric kernel_cpu_time $kernel seconds)
                    (Metric user_cpu_time $user seconds))}
            }
        }
        '^(HKCU|HKLM)(32|64)$' {
            $hive = if ($Matches[1] -eq 'HKCU') {'CurrentUser'} else {'LocalMachine'}
            Applications $hive ("Registry" + $Matches[2])
        }
        '^appx$' {
            Get-AppxPackage | ForEach-Object {
                Emit @{kind='application';name=$_.Name;version=[string]$_.Version;publisher=$_.Publisher}
            }
        }
        '^service$' {
            Get-CimInstance Win32_Service -Property Name,DisplayName,State,StartMode | ForEach-Object {
                Emit @{kind='service';name=$_.Name;display_name=$_.DisplayName;state=$_.State;start_mode=$_.StartMode}
            }
        }
        '^scheduled$' {
            Get-ScheduledTask | ForEach-Object {
                Emit @{kind='scheduled_task';name=($_.TaskPath + $_.TaskName);state=[string]$_.State}
            }
        }
        '^startup$' {
            Get-CimInstance Win32_StartupCommand -Property Name,Location | ForEach-Object {
                Emit @{kind='startup';name=$_.Name;location=$_.Location;state=$null}
            }
        }
        '^adapter$' {
            Get-NetAdapter | ForEach-Object {
                $speed = if ($null -ne $_.TransmitLinkSpeed) { $_.TransmitLinkSpeed / 1000000 }
                $medium = switch ([int]$_.NdisPhysicalMedium) { 1 {'wifi'} 9 {'wifi'} 10 {'bluetooth'} 14 {'ethernet'} default {'other'} }
                $metrics = @()
                if ($_.Status -eq 'Up') { $metrics = @((Metric link_speed $speed Mbps)) }
                Emit @{kind='adapter';name=$_.Name;virtual=$_.Virtual;medium=$medium;state=[string]$_.Status;metrics=$metrics}
            }
        }
        '^tcp$' {
            Get-NetTCPConnection | ForEach-Object {
                Emit @{kind='tcp';name='TCP';state=[string]$_.State;pid=$_.OwningProcess;local_address=$_.LocalAddress;local_port=$_.LocalPort;remote_address=$_.RemoteAddress;remote_port=$_.RemotePort}
            }
        }
        '^udp$' {
            Get-NetUDPEndpoint | ForEach-Object {
                Emit @{kind='udp';name='UDP';pid=$_.OwningProcess;local_address=$_.LocalAddress;local_port=$_.LocalPort}
            }
        }
        '^ping$' {
            $ping = New-Object Net.NetworkInformation.Ping
            try {
                $targets = @('127.0.0.1')
                $gateway = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
                    Where-Object OperationalStatus -eq Up | ForEach-Object { $_.GetIPProperties().GatewayAddresses } |
                    Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' -and $_.Address.ToString() -ne '0.0.0.0' } | Select-Object -First 1
                if ($gateway) { $targets += $gateway.Address.ToString() } else { Issue 'not_reported' }
                foreach ($address in $targets) {
                    try {
                        $reply = $ping.Send([ipaddress]$address, 1000)
                        $ms = if ($reply.Status -eq 'Success') { $reply.RoundtripTime }
                        Emit @{kind='ping';name=$address;state=[string]$reply.Status;metrics=@((Metric latency $ms ms))}
                    } catch { ReportFailure $_ }
                }
            } finally { $ping.Dispose() }
        }
        '^event$' {
            $query = $env:MARVIN_DIAGNOSTIC_FILTER | ConvertFrom-Json
            $filter = @{LogName='System';StartTime=[datetimeoffset]::Parse($query.start).LocalDateTime;EndTime=[datetimeoffset]::Parse($query.end).LocalDateTime}
            if ($query.provider) { $filter.ProviderName=$query.provider }
            if ($null -ne $query.level) { $filter.Level=[int]$query.level }
            try {
                Get-WinEvent -FilterHashtable $filter -MaxEvents 1025 | ForEach-Object {
                    Emit @{kind='event';name=$_.ProviderName;record_id=$_.RecordId;level=$_.Level;event_id=$_.Id;event_time=(Stamp $_.TimeCreated)}
                }
            } catch {
                if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound,*') { throw }
            }
        }
    }
} catch { ReportFailure $_ }
