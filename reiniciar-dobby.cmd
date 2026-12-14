@echo off
start "" /min powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0abrir-dobby.ps1" -Reiniciar -Acceso
exit /b
