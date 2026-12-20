<#
  Run ONCE, in the Windows session of the dedicated account that runs the rabbit agent:
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\setup-account.ps1
  Creates the messenger's ed25519 SSH key (no passphrase) in that account's profile,
  restricts it to that account, then prints the public key to add on the relay machine.
  Does nothing else.
#>
param([string]$Account = 'rabbit-r1')
$ErrorActionPreference = 'Stop'
if ($env:USERNAME -ne $Account) { Write-Host "Run this in the $Account session (current session: $env:USERNAME)." -ForegroundColor Red; exit 1 }

$dir = Join-Path $env:USERPROFILE '.ssh'
$key = Join-Path $dir 'messager_r1'
$keygen = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh-keygen.exe'
$me = "$env:COMPUTERNAME\$env:USERNAME"

New-Item -ItemType Directory -Path $dir -Force | Out-Null
if (Test-Path $key) {
    Write-Host "The key already exists ($key): nothing regenerated." -ForegroundColor Yellow
} else {
    & $keygen -t ed25519 -N '""' -C 'rabbit-agent-messenger' -f $key -q
    if ($LASTEXITCODE -ne 0) { throw "ssh-keygen failed (exit $LASTEXITCODE)" }
}

# Rights: .ssh folder and private key readable by this account and SYSTEM only
foreach ($path in @($dir, $key)) {
    & icacls $path /inheritance:r /grant:r "${me}:F" "*S-1-5-18:F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $path" }
}

Write-Host ''
Write-Host 'Private key rights:'
& icacls $key
Write-Host ''
Write-Host 'Public key to add on the relay machine:' -ForegroundColor Green
Get-Content "$key.pub"
