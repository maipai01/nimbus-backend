# Opens a free Cloudflare quick tunnel to the backend (dashboard + API on port 8000),
# writes the new https URL into .env (PUBLIC_BASE_URL, used for LINE images) and restarts the backend.
# Usage (from nimbus-backend):  powershell -ExecutionPolicy Bypass -File scripts\start_tunnel.ps1
# Keep this window open — closing it closes the public link. The URL changes every run.

param([string]$Cloudflared = "$PSScriptRoot\..\..\tools\cloudflared\cloudflared.exe")

$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\.."
# a fresh log file per run, so an older tunnel that is still running can't lock it
$log = Join-Path $env:TEMP ("nimbus-tunnel-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))

$running = @(Get-Process cloudflared -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
    Write-Host "Note: $($running.Count) other cloudflared tunnel(s) already running (PID $($running.Id -join ', '))." -ForegroundColor Yellow
    Write-Host "      Old links keep working until those windows are closed. Starting a new one anyway." -ForegroundColor Yellow
}

Write-Host "Starting Cloudflare tunnel -> http://localhost:8000 ..."
$p = Start-Process -FilePath $Cloudflared -ArgumentList @("tunnel", "--no-autoupdate", "--protocol", "http2", "--url", "http://localhost:8000") `
    -RedirectStandardError $log -PassThru -NoNewWindow

$url = $null
for ($i = 0; $i -lt 60 -and -not $url; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path $log) {
        $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
        if ($m) { $url = $m.Matches[0].Value }
    }
}
if (-not $url) { Write-Error "Tunnel did not start, see $log"; exit 1 }

$envFile = Join-Path $root ".env"
$lines = (Get-Content $envFile) -replace '^PUBLIC_BASE_URL=.*', "PUBLIC_BASE_URL=$url"
[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))  # no BOM (docker compose)
Push-Location $root; docker compose up -d backend | Out-Null; Pop-Location

Write-Host ""
Write-Host "  Public dashboard:  $url" -ForegroundColor Green
Write-Host "  Share it with your team. Control buttons ask for DASHBOARD_KEY from .env"
Write-Host "  Press Ctrl+C or close this window to stop the tunnel."
Wait-Process -Id $p.Id
