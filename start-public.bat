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

rem Stop any HireX server left over from an earlier run (it would block port 7860).
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 7860 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess); if ($p.CommandLine -match 'serve:app') { Stop-Process -Id $_.OwningProcess -Force; Write-Host 'Stopped an old HireX server.' } else { Write-Host ('Port 7860 is used by another program: ' + $p.Name) } }"

start "HireX Server" /d "%~dp0backend" cmd /k "set ENABLE_SCHEDULER=false&& set ENVIRONMENT=production&& .venv\Scripts\python.exe -m uvicorn serve:app --host 127.0.0.1 --port 7860"
echo Waiting for the server to start...
powershell -NoProfile -Command "for ($i = 0; $i -lt 60; $i++) { try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:7860/api/health).StatusCode -eq 200) { Write-Host 'Server is ready.'; exit 0 } } catch {} ; Start-Sleep -Seconds 2 }; Write-Host 'Server did not start. Check the HireX Server window for the error.'; exit 1"
if errorlevel 1 (
  pause
  exit /b 1
)
start "HireX Tunnel" cmd /k ""C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --no-autoupdate --url http://127.0.0.1:7860"
echo.
echo Look in the "HireX Tunnel" window for a line with https://....trycloudflare.com - that is your public link.
echo If your own browser says it cannot find the site, wait 2-3 minutes or open it on your phone.
pause
