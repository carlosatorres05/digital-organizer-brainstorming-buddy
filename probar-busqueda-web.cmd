@echo off
cd /d "%~dp0"
echo Prueba de la busqueda web de ChatGPT para Empleo.
echo Gasta muy poco de tu plan: como mucho 4 mensajes cortos.
echo.
python tests\probar_busqueda_web.py
echo.
pause
