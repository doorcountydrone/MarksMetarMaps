@echo off
cd /d "%~dp0"
echo Building .mpy files...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_mpy.ps1"
echo.
pause
