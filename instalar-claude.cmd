@echo off
setlocal
chcp 65001 >nul
title DOBBY - Conectar Claude
cd /d "%~dp0"
set "CLAUDE_EXE=%USERPROFILE%\.local\bin\claude.exe"

echo ============================================
echo   DOBBY - Instalar y conectar Claude Code
echo ============================================
echo.

if exist "%CLAUDE_EXE%" (
  echo [1/3] Claude Code ya esta instalado.
) else (
  echo [1/3] Instalando Claude Code con el instalador oficial.
  echo       No muestra progreso mientras descarga. Puede tardar unos minutos.
  powershell -NoProfile -Command "irm https://claude.ai/install.ps1 | iex"
)
if not exist "%CLAUDE_EXE%" (
  echo.
  echo No se encontro Claude Code despues de instalar.
  echo Copia lo que aparece arriba y mandaselo a Claude.
  goto end
)
"%CLAUDE_EXE%" --version
echo.

"%CLAUDE_EXE%" auth status 2>nul | findstr /R /C:"authMethod.*claude\.ai" >nul
if errorlevel 1 (
  echo [2/3] Se abrira tu navegador. Inicia sesion con tu cuenta de Claude y autoriza el acceso.
  echo       Si no se abre solo, copia el enlace que aparece aqui abajo.
  "%CLAUDE_EXE%" auth login --claudeai
  if errorlevel 1 (
    echo.
    echo No se completo el inicio de sesion. Cierra esta ventana y vuelve a abrir el archivo.
    goto end
  )
) else (
  echo [2/3] Ya tenias la sesion de Claude iniciada.
)
echo.

echo [3/3] Probando la conexion con un mensaje muy corto...
python "tests\probar_claude_real.py"
echo.
echo Ya puedes cerrar esta ventana y avisarle a Claude.

:end
echo.
pause
