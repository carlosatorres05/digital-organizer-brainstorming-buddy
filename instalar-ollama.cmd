@echo off
setlocal
chcp 65001 >nul
title DOBBY - Modelo local
cd /d "%~dp0"
set "OLLAMA_EXE=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"

echo ============================================
echo   DOBBY - Instalar y probar el modelo local
echo ============================================
echo.

where ollama >nul 2>nul
if not errorlevel 1 goto installed
if exist "%OLLAMA_EXE%" goto installed
echo [1/2] Instalando Ollama con el instalador oficial.
echo       No muestra mucho progreso mientras descarga.
powershell -NoProfile -Command "irm https://ollama.com/install.ps1 | iex"
echo.
goto models

:installed
echo [1/2] Ollama ya esta instalado.
echo.

:models
echo [2/2] Probando el modelo local. Si falta, se descargan unos 2.5 GB.
python "tests\probar_modelo_local.py"
echo.
echo Ya puedes cerrar esta ventana y avisarle a Claude.
echo.
pause
