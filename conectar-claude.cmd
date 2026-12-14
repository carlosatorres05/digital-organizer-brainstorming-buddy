@echo off
setlocal
chcp 65001 >nul
title DOBBY - Iniciar sesion en Claude
cd /d "%~dp0"
rem Abre el inicio de sesion oficial de Claude Code. Lo haces tu en el navegador; DOBBY no ve la contrasena ni el token.
set "CLAUDE_EXE=%USERPROFILE%\.local\bin\claude.exe"
if not exist "%CLAUDE_EXE%" for /f "delims=" %%i in ('where claude.exe 2^>nul') do set "CLAUDE_EXE=%%i"
if not exist "%CLAUDE_EXE%" (
  echo No se encontro Claude Code. Abre instalar-claude.cmd para instalarlo.
  goto end
)
echo ============================================
echo   DOBBY - Iniciar sesion en Claude
echo ============================================
echo.
echo Se abrira tu navegador. Entra con tu cuenta de Claude de pago y pulsa Autorizar.
echo Si no se abre solo, copia el enlace que aparece aqui abajo.
echo.
"%CLAUDE_EXE%" auth login --claudeai
if errorlevel 1 (
  echo.
  echo No se completo el inicio de sesion. Cierra esta ventana y vuelve a pulsar Iniciar sesion en DOBBY.
  goto end
)
echo.
echo Listo. Vuelve a DOBBY: la tarjeta de Claude se actualiza sola en unos segundos.
:end
echo.
pause
