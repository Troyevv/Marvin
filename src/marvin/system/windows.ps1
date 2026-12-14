# Trusted local queries. No script or command text is accepted from the client.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($row) {
    $row.observed_at = [DateTime]::UtcNow.ToString('o')
    [Console]::WriteLine((ConvertTo-Json -Compress -Depth 5 -InputObject $row))
}
$reportedIssues = @{}
function Issue($code) {
    if (!$reportedIssues.ContainsKey($code)) {
        $reportedIssues[$code] = $true
        [Console]::WriteLine((ConvertTo-Json -Compress @{issue=$code}))
    }
}
function Metric($name, $value, $unit) {
    $reason = if ($null -eq $value) {'not_reported'} else {$null}
    return @{name=$name; value=$value; unit=$unit; reason=$reason}
}
# Drop SMBIOS placeholders, empty identifiers and reserved zero readings.
function Reported($value) {
    $text = ([string]$value).Trim([char]0).Trim()
    if (!$text -or $text -match '^(unknown|none|n/a|not (specified|available)|unspecified|default string|to be filled by o[.]?e[.]?m[.]?|system (manufacturer|product name|version)|base board (manufacturer|product name|version)|0+|f{4,})$') {
        Issue 'not_reported'
        return $null
    }
    if ($text.Length -gt 512) { Issue 'invalid_source_data'; return $null }
    return $text
}
function Positive($value) {
    if ($value -gt 0) { return $value }
    # An empty pipeline can become {} inside a hashtable in Windows PowerShell 5.1.
    return $null
}
function InventoryDate($value) {
    if ($value -is [datetime]) { return $value.ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture) }
    Issue 'not_reported'
    return $null
}
function EdidText($bytes) {
    $text = foreach ($b in $bytes) {
        if (!$b -or $b -eq 10) { break }
        if ($b -ge 32 -and $b -le 126) { [char]$b }
    }
    return Reported (-join $text)
}
function Stamp($value) {
    if ($null -ne $value) { return $value.ToUniversalTime().ToString('o') }
}
function ReportFailure($record, [switch]$ReturnReason) {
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
    if ($ReturnReason) { return $reason }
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
                $model = Reported $_.Model
                Emit @{kind='computer';name=[string]$model;manufacturer=(Reported $_.Manufacturer)}
            }
        }
        '^processor$' {
            Get-CimInstance Win32_Processor -Property Name,Manufacturer,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed,SocketDesignation | ForEach-Object {
                Emit @{kind='cpu';socket=(Reported $_.SocketDesignation);name=[string](Reported $_.Name);manufacturer=(Reported $_.Manufacturer);metrics=@(
                    (Metric cores (Positive $_.NumberOfCores) count)
                    (Metric logical_processors (Positive $_.NumberOfLogicalProcessors) count)
                    (Metric clock (Positive $_.MaxClockSpeed) MHz))}
            }
        }
        '^board$' {
            $boards = @(Get-CimInstance Win32_BaseBoard -Property Product,Manufacturer,Version)
            if (!$boards.Count) { Issue 'not_reported' }
            foreach ($board in $boards) {
                Emit @{kind='computer';name=[string](Reported $board.Product)
                    manufacturer=(Reported $board.Manufacturer);version=(Reported $board.Version)}
            }
        }
        '^bios$' {
            $firmware = @(Get-CimInstance Win32_BIOS -Property SMBIOSBIOSVersion,Manufacturer,ReleaseDate)
            if (!$firmware.Count) { Issue 'not_reported' }
            foreach ($bios in $firmware) {
                Emit @{kind='computer';name='BIOS';bios_date=(InventoryDate $bios.ReleaseDate);manufacturer=(Reported $bios.Manufacturer)
                    version=(Reported $bios.SMBIOSBIOSVersion)}
            }
        }
        '^dimm$' {
            $types = @{18='DDR';19='DDR2';20='DDR2 FB-DIMM';24='DDR3';26='DDR4';27='LPDDR'
                       28='LPDDR2';29='LPDDR3';30='LPDDR4';34='DDR5';35='LPDDR5'}
            $forms = @{7='SIMM';8='DIMM';9='TSOP';12='SO-DIMM';13='SRIMM';14='SMD';15='SSMP'
                       16='QFP';17='TQFP';18='SOIC';19='LCC';20='PLCC';21='BGA';22='FPBGA';23='LGA'}
            $modules = @(Get-CimInstance Win32_PhysicalMemory -Property DeviceLocator,BankLabel,PartNumber,Manufacturer,Capacity,SMBIOSMemoryType,FormFactor,Speed,ConfiguredClockSpeed,DataWidth)
            if (!$modules.Count) { Issue 'not_reported' }
            foreach ($module in $modules) {
                $speed = Positive $module.Speed
                $configured = Positive $module.ConfiguredClockSpeed
                $width = Positive $module.DataWidth
                if ($speed -in 65535,4294967295) { $speed = $null }
                if ($configured -in 65535,4294967295) { $configured = $null }
                if ($width -eq 65535) { $width = $null }
                if (!$speed -or !$configured -or !$width) { Issue 'not_reported' }
                Emit @{kind='memory';name=[string](Reported $module.PartNumber)
                    manufacturer=(Reported $module.Manufacturer)
                    metrics=@((Metric capacity (Positive $module.Capacity) bytes))
                    dimm=@{slot=(Reported $module.DeviceLocator);bank=(Reported $module.BankLabel)
                        memory_type=(Reported $types[[int]$module.SMBIOSMemoryType])
                        form_factor=(Reported $forms[[int]$module.FormFactor])
                        speed_mt_s=$speed;configured_mt_s=$configured;data_width_bits=$width}}
            }
        }
        '^monitor$' {
            $screens = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorID -Filter 'Active = TRUE' -Property UserFriendlyName,ManufacturerName,ProductCodeID,YearOfManufacture)
            if (!$screens.Count) { Issue 'not_reported' }
            foreach ($screen in $screens) {
                $model = EdidText $screen.UserFriendlyName
                $vendor = EdidText $screen.ManufacturerName
                $product = EdidText $screen.ProductCodeID
                $year = if ($screen.YearOfManufacture -ge 1990 -and $screen.YearOfManufacture -le [datetime]::UtcNow.Year) {
                    $screen.YearOfManufacture
                } else { Issue 'not_reported'; $null }
                Emit @{kind='graphics';name=[string]$model;manufacturer=$vendor
                    monitor=@{product_code=$product;manufacture_year=$year}}
            }
        }
        '^pnp$' {
            # Join only in this process. Neither the device path nor the machine name is emitted.
            $devices = @(Get-CimInstance Win32_PnPEntity -Filter "Present = TRUE AND (PNPClass IS NULL OR PNPClass <> 'Net')" -Property DeviceID,Description,Manufacturer,PNPClass,ClassGuid,Status,ConfigManagerErrorCode)
            if (!$devices.Count) { Issue 'not_reported'; break }
            $drivers = @{}
            $present = @{}
            foreach ($device in $devices) { if ($device.DeviceID) { $present[$device.DeviceID] = $true } }
            $driverIssue = $null
            try {
                Get-CimInstance Win32_PnPSignedDriver -OperationTimeoutSec 8 -Property DeviceID,DriverProviderName,DriverVersion,DriverDate,IsSigned | ForEach-Object {
                    if ($_.DeviceID -and $present.ContainsKey($_.DeviceID)) {
                        if ($drivers.ContainsKey($_.DeviceID)) { $drivers[$_.DeviceID] = $null }
                        else { $drivers[$_.DeviceID] = $_ }
                    }
                }
            } catch {
                $driverIssue = ReportFailure $_ -ReturnReason
            }
            foreach ($device in ($devices | Sort-Object PNPClass,Description,DeviceID)) {
                if ($device.PNPClass -eq 'Net' -or $device.ClassGuid -eq '{4d36e972-e325-11ce-bfc1-08002be10318}') { continue }
                $driver = $null
                $reason = $null
                $provider = $null
                $version = $null
                $date = $null
                $signed = $null
                if ($device.DeviceID) { $driver = $drivers[$device.DeviceID] }
                if ($driver) {
                    $provider = Reported $driver.DriverProviderName
                    $version = Reported $driver.DriverVersion
                    $date = InventoryDate $driver.DriverDate
                    $signed = $driver.IsSigned
                } else {
                    $reason = if ($driverIssue) { $driverIssue } else { 'not_reported' }
                    Issue $reason
                }
                if ($null -eq $device.ConfigManagerErrorCode -or ($driver -and $null -eq $driver.IsSigned)) { Issue 'not_reported' }
                Emit @{kind='computer';name=[string](Reported $device.Description)
                    manufacturer=(Reported $device.Manufacturer);version=$version
                    pnp=@{device_class=(Reported $device.PNPClass);status=(Reported $device.Status)
                        problem_code=$device.ConfigManagerErrorCode;driver_provider=$provider
                        driver_date=$date;signed=$signed;driver_reason=$reason}}
            }
        }
        '^display$' {
            Get-CimInstance Win32_VideoController -Property Name,AdapterCompatibility,DriverVersion | ForEach-Object {
                Emit @{kind='graphics';name=[string](Reported $_.Name);manufacturer=(Reported $_.AdapterCompatibility);version=(Reported $_.DriverVersion)}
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
                $number = $null
                if ($_.UniqueId -and $numbers.ContainsKey($_.UniqueId) -and $numbers[$_.UniqueId].Count -eq 1) { $number = $numbers[$_.UniqueId][0] }
                Emit @{kind='disk';disk_number=$number;device_id=$_.UniqueId;name=[string](Reported $_.FriendlyName)
                    physical=@{manufacturer=(Reported $_.Manufacturer);media_type=(Reported $_.MediaType)
                        bus_type=(Reported $_.BusType);firmware=(Reported $_.FirmwareVersion)}
                    health=$health;health_reason=$reason;metrics=@((Metric capacity (Positive $_.Size) bytes))}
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
                Emit @{kind='adapter';name=$_.Name
                    adapter=@{model=(Reported $_.InterfaceDescription);driver_provider=(Reported $_.DriverProvider)
                        driver_version=(Reported $_.DriverVersion)}
                    virtual=$_.Virtual;medium=$medium;state=[string]$_.Status;metrics=$metrics}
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
                $route = Get-NetRoute -AddressFamily IPv4 -PolicyStore ActiveStore -ErrorAction Stop |
                    Where-Object { $_.DestinationPrefix -eq '0.0.0.0/0' -and $_.State -ne 'Dead' } |
                    Sort-Object @{Expression={ $_.RouteMetric + $_.InterfaceMetric }}, InterfaceIndex | Select-Object -First 1
                if (!$route) { Issue 'not_reported' }
                elseif ($route.NextHop -eq '0.0.0.0') { Issue 'unsupported' }
                else { $targets += $route.NextHop }
                foreach ($address in $targets) {
                    try {
                        $reply = $ping.Send([ipaddress]$address, 1000)
                        $ms = if ($reply.Status -eq 'Success') { $reply.RoundtripTime }
                        Emit @{kind='ping';name=$address;interface_index=$route.InterfaceIndex;state=[string]$reply.Status;metrics=@((Metric latency $ms ms))}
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
