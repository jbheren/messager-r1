<#
  Creates the "r1 bridge" scheduled task for the account running this script (the rabbit agent's
  dedicated account), started at its logon, then starts it. No administrator rights needed.
  From your own session:
    runas /user:rabbit-r1 "powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\install-bridge-task.ps1 -RelayHost user@laptop"
#>
param(
    [Parameter(Mandatory = $true)][string]$RelayHost,
    [string]$Account = 'rabbit-r1',
    [string]$Bridge = 'C:\messager-r1\r1-bridge.ps1'
)
$ErrorActionPreference = 'Stop'
if ($env:USERNAME -ne $Account) { Write-Host "Run this as $Account (current account: $env:USERNAME)." -ForegroundColor Red; Read-Host 'Enter to close'; exit 1 }
$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $Bridge -RelayHost $RelayHost"
$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName 'r1 bridge' -Action $a -Trigger $t -Settings $s -Force | Out-Null
Start-ScheduledTask 'r1 bridge'
Start-Sleep 3
$ok = Test-NetConnection 127.0.0.1 -Port 8091 -WarningAction SilentlyContinue -InformationLevel Quiet
Write-Host "Task 'r1 bridge' created for $env:USERNAME; bridge listening on 127.0.0.1:8091: $ok" -ForegroundColor Green
Read-Host 'Enter to close'
