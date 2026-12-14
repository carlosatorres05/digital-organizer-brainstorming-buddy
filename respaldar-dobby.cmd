@echo off
setlocal
chcp 65001 >nul
title DOBBY - Respaldo
cd /d "%~dp0"
echo ============================================
echo   DOBBY - Respaldo a Google Drive
echo ============================================
echo.
echo Copia el programa y una copia segura de la base a DOBBY-respaldo.
echo La carpeta activa no se mueve y las claves guardadas no viajan en la copia.
echo.
python -m workbench.backup %*
if errorlevel 1 (
  echo.
  echo No se hizo el respaldo. Lee el mensaje de arriba.
)
echo.
pause
