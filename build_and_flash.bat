@echo off
cd /d "%~dp0"
echo Building .mpy and flashing Pico (close Thonny first)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_mpy.ps1" -Flash
echo.
pause
