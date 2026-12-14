@echo off
setlocal
chcp 65001 >nul
title DOBBY - Conectar Gemini
cd /d "%~dp0"
set "AGY="
for %%P in (agy.exe) do set "AGY=%%~$PATH:P"
if not defined AGY if exist "%USERPROFILE%\.local\bin\agy.exe" set "AGY=%USERPROFILE%\.local\bin\agy.exe"
if not defined AGY if exist "%LOCALAPPDATA%\agy\bin\agy.exe" set "AGY=%LOCALAPPDATA%\agy\bin\agy.exe"

echo ============================================
echo   DOBBY - Instalar y conectar Gemini
echo ============================================
echo.

if defined AGY goto installed
echo [1/3] Instalando Antigravity CLI con el instalador oficial de Google.
powershell -NoProfile -Command "irm https://antigravity.google/cli/install.ps1 | iex"
if exist "%USERPROFILE%\.local\bin\agy.exe" set "AGY=%USERPROFILE%\.local\bin\agy.exe"
if exist "%LOCALAPPDATA%\agy\bin\agy.exe" set "AGY=%LOCALAPPDATA%\agy\bin\agy.exe"
if defined AGY goto check
echo.
echo No encontre agy despues de instalar.
echo Cierra PowerShell, abre uno nuevo y vuelve a abrir este archivo.
goto end

:installed
echo [1/3] Antigravity CLI ya esta instalado.

:check
"%AGY%" --version
echo.
if not exist "data\gemini-runtime" mkdir "data\gemini-runtime"
python "tests\probar_gemini_real.py" --login-check
if not errorlevel 2 goto probe

echo [2/3] Falta iniciar sesion. Se abrira Antigravity CLI en esta ventana:
echo   1. Elige "Google OAuth" y presiona Enter.
echo   2. Inicia sesion en el navegador con tu cuenta de Google AI Pro.
echo   3. Copia el codigo que te da el navegador y pegalo aqui.
echo   4. Acepta los terminos y confia en la carpeta, que esta vacia.
echo   5. Cuando aparezca el cuadro para escribir, escribe /quit y presiona Enter.
echo      Si no se cierra, presiona Ctrl+C dos veces.
echo.
pause
pushd "data\gemini-runtime"
"%AGY%"
popd
echo.

:probe
echo [3/3] Probando Gemini con dos mensajes muy cortos...
python "tests\probar_gemini_real.py"
echo.
echo Ya puedes cerrar esta ventana y avisarle a Claude.

:end
echo.
pause
