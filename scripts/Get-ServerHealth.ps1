<#
.SYNOPSIS
  Collect a Windows server health snapshot as JSON.

.DESCRIPTION
  Gathers CPU, memory, disk free space, the state of services that should be
  running, recent System-log errors, and uptime. The JSON is consumed by
  src/analyze.py, which scores severity and suggests next steps.

  Run with -Demo to emit sample data on any machine (useful for trying the
  analyzer without a Windows server).

.EXAMPLE
  .\Get-ServerHealth.ps1 -OutFile health.json
  .\Get-ServerHealth.ps1 -Demo | python ..\src\analyze.py /dev/stdin
#>
[CmdletBinding()]
param(
    [string]$OutFile,
    [string[]]$WatchServices = @('Spooler', 'W32Time', 'WinRM'),
    [int]$ErrorWindowHours = 24,
    [switch]$Demo
)

if ($Demo) {
    $snapshot = [ordered]@{
        hostname       = 'DEMO-SERVER-01'
        collected_at   = (Get-Date).ToString('o')
        cpu_percent    = 93
        memory_percent = 71
        uptime_days    = 112
        disks          = @(
            @{ drive = 'C:'; free_percent = 8 },
            @{ drive = 'D:'; free_percent = 46 }
        )
        services       = @(
            @{ name = 'Spooler'; status = 'Stopped'; expected_running = $true },
            @{ name = 'W32Time'; status = 'Running'; expected_running = $true }
        )
        recent_errors  = @()
    }
}
else {
    $os = Get-CimInstance Win32_OperatingSystem
    $cpu = (Get-CimInstance Win32_Processor |
        Measure-Object -Property LoadPercentage -Average).Average
    $memUsed = 100 - [math]::Round(
        ($os.FreePhysicalMemory / $os.TotalVisibleMemorySize) * 100)

    $disks = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' |
        ForEach-Object {
            @{
                drive        = $_.DeviceID
                free_percent = [math]::Round(($_.FreeSpace / $_.Size) * 100)
            }
        }

    $services = foreach ($name in $WatchServices) {
        $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
        @{
            name             = $name
            status           = if ($svc) { "$($svc.Status)" } else { 'NotFound' }
            expected_running = $true
        }
    }

    $since = (Get-Date).AddHours(-$ErrorWindowHours)
    $errors = Get-WinEvent -FilterHashtable @{
        LogName = 'System'; Level = 2; StartTime = $since
    } -ErrorAction SilentlyContinue |
        Select-Object -First 100 |
        ForEach-Object {
            @{ source = $_.ProviderName; event_id = $_.Id
               time = $_.TimeCreated.ToString('o') }
        }

    $snapshot = [ordered]@{
        hostname       = $env:COMPUTERNAME
        collected_at   = (Get-Date).ToString('o')
        cpu_percent    = [int]$cpu
        memory_percent = [int]$memUsed
        uptime_days    = [int]((Get-Date) - $os.LastBootUpTime).TotalDays
        disks          = @($disks)
        services       = @($services)
        recent_errors  = @($errors)
    }
}

$json = $snapshot | ConvertTo-Json -Depth 5
if ($OutFile) { $json | Set-Content -Path $OutFile -Encoding utf8 }
else { $json }
