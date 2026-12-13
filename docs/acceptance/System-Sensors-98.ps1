# Windows PowerShell 5.1 / PowerShell 7 x64. Read only. Output: one redacted JSON object.
& {
    $ErrorActionPreference = 'Stop'
    if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitProcess) {
        throw 'Use 64-bit PowerShell on Windows.'
    }
    Add-Type -AssemblyName System.ServiceProcess
    $win = [Environment]::GetFolderPath('Windows')
    $programs = [Environment]::GetFolderPath('ProgramFiles')
    $base = $programs + '\MarvinSystemSensors'
    $expected = 'FCA6E7D58B0CF38DBB913A2B9E532F48629145D395F454B16A9F58E97B8D3940'
    $since = (Get-Date).AddDays(-30)
    function Read-Failure($failure) {
        $e = $failure.Exception.GetBaseException()
        if ($e -is [UnauthorizedAccessException] -or $e.NativeErrorCode -eq 5) { return 'access_denied' }
        if ($e.NativeErrorCode -eq 1060 -or $failure.CategoryInfo.Category -eq 'ObjectNotFound') { return 'missing' }
        return ('unavailable:0x{0:X8}' -f $e.HResult)
    }
    function Read-Binary($path, $label) {
        $r = [ordered]@{path=$label}
        try {
            $item = Get-Item -LiteralPath $path -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { $r.error='reparse_point'; return $r }
            $v = $item.VersionInfo
            $r.version = '{0}.{1}.{2}.{3}' -f $v.FileMajorPart,$v.FileMinorPart,$v.FileBuildPart,$v.FilePrivatePart
            $r.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
            if ($item.Name -eq 'PawnIO.sys') { $r.matchesSensorPin = $r.sha256 -eq $expected }
            $sig = Get-AuthenticodeSignature -LiteralPath $path
            $r.signature = [string]$sig.Status
            $r.type = [string]$sig.SignatureType
            if ($sig.SignerCertificate) { $r.signerThumbprint = $sig.SignerCertificate.Thumbprint }
        } catch { $r.error = Read-Failure $_ }
        return $r
    }
    function Read-ServiceState($name) {
        $r = [ordered]@{name=$name}
        try {
            $svc = [System.ServiceProcess.ServiceController]::new($name)
            try { $r.state = $svc.Status.ToString() } finally { $svc.Dispose() }
        } catch { $r.state = Read-Failure $_ }
        try {
            $k = Get-ItemProperty -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
            $r.start = [int]$k.Start
            $r.serviceType = [int]$k.Type
            $raw = [string]$k.ImagePath
            if (!$raw) { $r.path='missing'; return $r }
            $p = $raw.Trim().Trim('"')
            $r.quoted = $raw.StartsWith('"')
            if ($p.StartsWith('\??\')) { $p=$p.Substring(4) }
            $p = $p -replace '^(\\SystemRoot|%SystemRoot%)\\', ($win+'\')
            if (![IO.Path]::IsPathRooted($p)) { $p = "$win\$p" }
            if ($name -eq 'PawnIO' -and $p.StartsWith("$win\", [StringComparison]::OrdinalIgnoreCase) -and
                $p.Substring($win.Length) -match '^\\System32\\(drivers|DriverStore\\FileRepository\\pawnio\.inf_amd64_[a-f0-9]+)\\PawnIO\.sys$') {
                $r.path = '%SystemRoot%' + $p.Substring($win.Length)
                $r.image = Read-Binary $p $r.path
            } elseif ($name -eq 'PawnIO' -and $p -eq "$programs\PawnIO\PawnIO.sys") {
                $r.path = '%ProgramFiles%\PawnIO\PawnIO.sys'
                $r.image = Read-Binary $p $r.path
            } elseif ($name -eq 'MarvinSystemSensors' -and $p -eq "$base\MarvinSystemSensors.exe") {
                $r.path = '%ProgramFiles%\MarvinSystemSensors\MarvinSystemSensors.exe'
            } else { $r.path = 'nonstandard_redacted' }
        } catch { $r.registryError = Read-Failure $_ }
        return $r
    }
    function Read-Events($channel) {
        $r = [ordered]@{channel=$channel; scanned=0; matches=@()}
        try {
            $r.enabled = (Get-WinEvent -ListLog $channel).IsEnabled
            $filter = @{LogName=$channel; StartTime=$since}
            if ($channel -eq 'System') {
                $filter.ProviderName = @('Service Control Manager','Microsoft-Windows-Kernel-PnP','Microsoft-Windows-Kernel-Boot')
            }
            Get-WinEvent -FilterHashtable $filter -MaxEvents 4096 | ForEach-Object {
                $r.scanned++
                # Never emit event XML, messages, arbitrary strings, accounts or host identifiers.
                $values = @($_.Properties | ForEach-Object { [string]$_.Value })
                $targets = @('PawnIO','MarvinSystemSensors','LibreHardwareMonitor','Marvin · аппаратные датчики') |
                    Where-Object { ($values -join ' ') -match [regex]::Escape($_) }
                if ($targets -and $r.matches.Count -lt 32) {
                    $r.matches += [ordered]@{
                        utc=$_.TimeCreated.ToUniversalTime().ToString('o')
                        provider=$_.ProviderName; id=$_.Id; level=$_.Level
                        target=if ($targets -contains 'PawnIO') {'PawnIO'} else {'Sensors'}
                        codes=@($values | Where-Object { $_ -match '^(%%\d{1,8}|0x[0-9a-f]{1,8}|-?\d{1,10})$' } | Select-Object -First 8)
                    }
                }
            }
            $r.limitReached = $r.scanned -eq 4096 -or $r.matches.Count -eq 32
        } catch {
            if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { $r.error = Read-Failure $_ }
        }
        return $r
    }
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    $report = [ordered]@{
        utc=[datetime]::UtcNow.ToString('o')
        admin=$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        osBuild=[Environment]::OSVersion.Version.Build
        expectedDriverSha256=$expected
        driver=Read-ServiceState 'PawnIO'
        service=Read-ServiceState 'MarvinSystemSensors'
        files=@()
        products=@()
        eventStartUtc=$since.ToUniversalTime().ToString('o')
    }
    foreach ($file in 'MarvinSystemSensors.exe','LibreHardwareMonitorLib.dll','PawnIO_setup.exe') {
        $report.files += Read-Binary "$base\$file" "%ProgramFiles%\MarvinSystemSensors\$file"
    }
    if (!$report.driver.image) {
        $report.files += Read-Binary "$programs\PawnIO\PawnIO.sys" '%ProgramFiles%\PawnIO\PawnIO.sys'
    }
    $report.files += Read-Binary "$win\System32\drivers\PawnIO.sys" '%SystemRoot%\System32\drivers\PawnIO.sys'
    try {
        $root = "$win\System32\DriverStore\FileRepository"
        foreach ($dir in (Get-ChildItem -LiteralPath $root -Filter 'pawnio.inf_amd64_*' -Directory |
                Where-Object { $_.Name -match '^pawnio\.inf_amd64_[a-f0-9]+$' -and !($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
                Select-Object -First 12)) {
            foreach ($file in 'PawnIO.sys','PawnIO.cat') {
                $report.files += Read-Binary "$($dir.FullName)\$file" "%SystemRoot%\System32\DriverStore\FileRepository\$($dir.Name)\$file"
            }
        }
    } catch { $report.storeError=Read-Failure $_ }
    foreach ($view in 'SOFTWARE','SOFTWARE\WOW6432Node') {
        try {
            Get-ItemProperty "HKLM:\$view\Microsoft\Windows\CurrentVersion\Uninstall\*" |
                Where-Object { $_.PSChildName -eq 'PawnIO' -or $_.DisplayName -in 'PawnIO','Marvin System Sensors' } |
                ForEach-Object {
                    $report.products += @{
                        view=$view; product=if ($_.PSChildName -eq 'PawnIO') {'PawnIO'} else {$_.DisplayName}
                        version=if ($_.DisplayVersion -match '^\d+(\.\d+){1,3}$') {$_.DisplayVersion} else {'unknown'}
                    }
                }
        } catch { $report.registryError=Read-Failure $_ }
    }
    try {
        $file = Get-Item -LiteralPath "$base\observation.json"
        if ($file.Length -gt 131072 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'invalid' }
        $page = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        $report.snapshot = @{
            protocol=[int]$page.protocol
            utc=([datetimeoffset]$page.observed_at).UtcDateTime.ToString('o')
            issue=if (!$page.issue) {'none'} elseif ($page.issue -in 'driver_unavailable','access_denied','source_unavailable','no_sensor') {$page.issue} else {'unknown'}
            rows=@($page.rows).Count
        }
    } catch { $report.snapshotError=Read-Failure $_ }
    $report.events = @(Read-Events 'System'; Read-Events 'Microsoft-Windows-CodeIntegrity/Operational')
    $report | ConvertTo-Json -Depth 8
}
