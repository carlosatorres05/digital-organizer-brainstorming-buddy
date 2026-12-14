@echo off
setlocal
chcp 65001 >nul
title DOBBY - Cuota de Gemini (Antigravity)
rem Abre Antigravity CLI para que veas tu cuota con /usage. No manda mensajes por si solo.
set "AGY_EXE=%LOCALAPPDATA%\agy\bin\agy.exe"
if not exist "%AGY_EXE%" for /f "delims=" %%i in ('where agy.exe 2^>nul') do set "AGY_EXE=%%i"
if not exist "%AGY_EXE%" (
  echo No se encontro Antigravity CLI. Abre instalar-gemini.cmd para instalarlo.
  goto end
)
rem Una carpeta vacia: asi Antigravity no lee ni toca la carpeta de DOBBY.
if not exist "%TEMP%\dobby-agy" mkdir "%TEMP%\dobby-agy"
cd /d "%TEMP%\dobby-agy"
echo ============================================
echo   Cuota de Gemini en tu plan (Antigravity)
echo ============================================
echo.
echo Escribe /usage y pulsa Enter. Veras la cuota de 5 horas y la semanal.
echo Gemini Flash y Gemini Pro comparten la misma cuota. Para salir escribe /quit.
echo No escribas otras tareas aqui: gastarian tu plan fuera de DOBBY.
echo.
"%AGY_EXE%"
:end
echo.
pause
