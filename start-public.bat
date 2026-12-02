@echo off
rem Puts HireX on the internet from this laptop through a free Cloudflare quick tunnel.
rem The public link (https://....trycloudflare.com) appears in the "HireX Tunnel" window and changes on every start.
rem It works only while this laptop and both windows stay open. Close the two windows to stop.
rem Needs: cloudflared (winget install Cloudflare.cloudflared) and a strong JWT_SECRET in .env.

echo Building the website...
call npm --prefix "%~dp0frontend" run build
if errorlevel 1 (
  echo Website build failed. Fix the error above and run this again.
  pause
  exit /b 1
)

start "HireX Server" /d "%~dp0backend" cmd /k "set ENABLE_SCHEDULER=false&& set ENVIRONMENT=production&& .venv\Scripts\python.exe -m uvicorn serve:app --host 127.0.0.1 --port 7860"
echo Waiting for the server to start...
timeout /t 25 /nobreak >nul
start "HireX Tunnel" cmd /k ""C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --no-autoupdate --url http://127.0.0.1:7860"
echo.
echo Look in the "HireX Tunnel" window for a line with https://....trycloudflare.com - that is your public link.
echo If your own browser says it cannot find the site, wait 2-3 minutes or open it on your phone.
pause
