<#
  Restarts the r1 bridge (the "r1 bridge" task of the rabbit agent's account) so that it picks up
  the latest r1-bridge.ps1.
  From your own session:
    runas /user:rabbit-r1 "powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\restart-bridge.ps1"
#>
param([string]$Account = 'rabbit-r1', [string]$Task = 'r1 bridge')
if ($env:USERNAME -ne $Account) { Write-Host "Run this as $Account (current account: $env:USERNAME)." -ForegroundColor Red; Read-Host 'Enter to close'; exit 1 }
Stop-ScheduledTask $Task -ErrorAction SilentlyContinue
Start-Sleep 2
Start-ScheduledTask $Task
Start-Sleep 3
$ok = Test-NetConnection 127.0.0.1 -Port 8091 -WarningAction SilentlyContinue -InformationLevel Quiet
Write-Host "r1 bridge restarted; listening on 127.0.0.1:8091: $ok" -ForegroundColor Green
Read-Host 'Enter to close'
