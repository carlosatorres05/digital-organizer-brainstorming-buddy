@echo off
setlocal
chcp 65001 >nul
title DOBBY - Ventana propia
cd /d "%~dp0"

echo ============================================
echo   DOBBY - Instalar su ventana propia
echo ============================================
echo.
echo DOBBY tendra su propia ventana de Windows, sin Chrome.
echo Usa el motor de Edge que ya trae Windows (WebView2) y el paquete pywebview.
echo DOBBY se podra seguir abriendo en Chrome en http://127.0.0.1:8765
echo.

echo [1/2] Instalando pywebview para tu usuario (sin permisos de administrador).
python -m pip install --user --upgrade pywebview
echo.

echo [2/2] Comprobando.
python -c "import webview; print('pywebview', webview.__version__ if hasattr(webview, '__version__') else 'listo')"
if errorlevel 1 (
  echo.
  echo No se pudo instalar. Copia lo que sale arriba y mandaselo a Claude.
  echo DOBBY sigue abriendose como antes.
) else (
  echo.
  echo Listo. Cierra DOBBY y abrelo desde su icono: se abrira en su propia ventana.
)
echo.
pause
