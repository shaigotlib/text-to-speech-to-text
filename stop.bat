@echo off
rem Text To Speech To Text - Quick Stop (Without Uninstalling)
echo ========================================================
echo  Text To Speech To Text - Stop
echo ========================================================
echo.

cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop.ps1"

echo.
ping -n 3 127.0.0.1 >nul
