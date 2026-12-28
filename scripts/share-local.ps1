# Share the local ECIP stack over a free HTTPS Cloudflare Quick Tunnel ($0, no signup).
# Run .\scripts\start-local.ps1 first so :5173, :8080, and :8000 are running.
param(
    [int]$Port = 5173
)

$Root = Split-Path -Parent $PSScriptRoot
$Cloudflared = "$Root\.tools\cloudflared.exe"
if (-not (Test-Path $Cloudflared)) {
    $Cloudflared = Get-Command cloudflared -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
}
if (-not $Cloudflared) {
    $DefaultPath = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
    if (Test-Path $DefaultPath) {
        $Cloudflared = $DefaultPath
    }
}

if (-not $Cloudflared) {
    Write-Host "cloudflared is not installed. Install it with:" -ForegroundColor Red
    Write-Host "  winget install --id Cloudflare.cloudflared -e" -ForegroundColor Yellow
    exit 1
}

Write-Host "Starting Cloudflare Quick Tunnel to http://localhost:$Port ..." -ForegroundColor Cyan
Write-Host "UI, Java Control Plane (proxied), and MCP (/mcp) will all be served from the printed HTTPS URL." -ForegroundColor Green
Write-Host "Security reminder: stop with Ctrl+C when done, and override ECIP_TOKEN_SECRET/demo password for shared use." -ForegroundColor Yellow
Write-Host ""

& $Cloudflared tunnel --url "http://localhost:$Port"
