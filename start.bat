@echo off
rem Text To Speech To Text Background Launcher
echo ========================================================
echo  Starting Text To Speech To Text in the background
echo  Hotkeys (configurable in spech-to-text.cng):
echo    Read / Stop:          Ctrl + Alt + R
echo    Translate and read:   Ctrl + Alt + T
echo    Describe Window:      Ctrl + Alt + D
echo    Voice Listen:         Ctrl + Alt + L
echo    Navigate Links:       Ctrl + Alt + N
echo    Pause / Resume:       Ctrl + Alt + Enter
echo    Speed Up / Down:      Ctrl + Alt + Up / Down
echo    Skip Word Next:       Ctrl + Alt + Right
echo    Move Back Word:       Ctrl + Alt + Left
echo    Toggle Passthrough:   Ctrl + Alt + \
echo ========================================================

rem Terminate any previous main.pyw instances cleanly
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*main.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1

rem Launch main.pyw silently using pythonw
start "" pythonw "%~dp0main.pyw"

echo [OK] Text To Speech To Text is now running in your system tray!
echo Select any text in PowerShell, Notepad, Outlook, etc.
echo and press Ctrl + Alt + R to read it aloud.
echo Press Ctrl + Alt + \ to toggle shortcut passthrough.
echo ========================================================
ping -n 3 127.0.0.1 >nul

