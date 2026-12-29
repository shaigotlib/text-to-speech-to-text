<#
.SYNOPSIS
    Stops any currently running instances of Text To Speech To Text without uninstalling or removing startup shortcuts.
#>

$ErrorActionPreference = "SilentlyContinue"

Write-Host "=========================================" -ForegroundColor Yellow
Write-Host " Stopping Text To Speech To Text         " -ForegroundColor Yellow
Write-Host "=========================================" -ForegroundColor Yellow

$stopped = 0
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*main.pyw*" } | ForEach-Object {
    Write-Host "[*] Stopping Text To Speech To Text process (PID: $($_.ProcessId))..." -ForegroundColor Yellow
    Stop-Process -Id $_.ProcessId -Force
    $stopped++
}

if ($stopped -gt 0) {
    Write-Host "[OK] Text To Speech To Text stopped successfully ($($stopped) instances terminated)." -ForegroundColor Green
    Write-Host "     Note: Auto-start and shortcuts remain configured. Run .\start.bat to start again." -ForegroundColor Gray
} else {
    Write-Host "[*] No active Text To Speech To Text instances were currently running." -ForegroundColor Cyan
}

Write-Host "=========================================" -ForegroundColor Yellow
