@echo off
setlocal
cd /d "%~dp0"

echo Menunggu server AQUATRACE pada http://127.0.0.1:5000...
for /l %%i in (1,1,30) do (
    curl.exe -sS --fail http://127.0.0.1:5000/health >nul 2>&1
    if not errorlevel 1 goto :START_TUNNEL
    timeout /t 1 /nobreak >nul
)

echo [ERROR] Server AQUATRACE belum aktif.
echo Jalankan shortcut "AQUATRACE - Run Server" terlebih dahulu.
pause
exit /b 1

:START_TUNNEL
echo Server aktif. Membuka tunnel ngrok...
ngrok http 5000 --log=stdout
