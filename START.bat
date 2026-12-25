@echo off
title Axiom - Evidence-Backed Decision-Maker Intelligence
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "LOGDIR=%ROOT%\logs"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"

if /I "%~1"=="stop" goto :STOP_ALL
if /I "%~1"=="status" goto :SHOW_STATUS

echo ================================================================
echo   AXIOM  ^|  Evidence-backed decision-maker intelligence
echo ================================================================
echo   Port Map:
echo     Frontend UI  : http://localhost:3000
echo     Backend API  : http://127.0.0.1:8000
echo     Firecrawl    : http://127.0.0.1:3002  (Docker, JS crawler)
echo     SearXNG      : http://127.0.0.1:8080  (Docker, web search)
echo     Local LLM    : http://127.0.0.1:8090  (auto-loads on demand)
echo ================================================================
echo.

powershell -NoProfile -Command ^
  "$ports = @(8000, 3000, 8090); " ^
  "foreach ($p in $ports) { " ^
  "  Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { " ^
  "    $proc = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; " ^
  "    if ($proc -and $proc.ProcessName -in @('python','python3','node','llama-server')) { " ^
  "      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue " ^
  "    } " ^
  "  } " ^
  "}"

echo [1/2] Starting Axiom Backend API in background (logs\backend.log)...
powershell -NoProfile -Command ^
  "Start-Process -WindowStyle Hidden -FilePath '%ROOT%\backend\.venv\Scripts\python.exe' " ^
  "-ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000' " ^
  "-WorkingDirectory '%ROOT%\backend' " ^
  "-RedirectStandardOutput '%LOGDIR%\backend.log' " ^
  "-RedirectStandardError '%LOGDIR%\backend.err.log'"

echo [2/2] Starting Axiom Frontend UI in background (logs\frontend.log)...
powershell -NoProfile -Command ^
  "$env:NODE_OPTIONS='--use-system-ca'; " ^
  "Start-Process -WindowStyle Hidden -FilePath 'cmd.exe' " ^
  "-ArgumentList '/c','set NODE_OPTIONS=--use-system-ca && npm run dev' " ^
  "-WorkingDirectory '%ROOT%\frontend' " ^
  "-RedirectStandardOutput '%LOGDIR%\frontend.log' " ^
  "-RedirectStandardError '%LOGDIR%\frontend.err.log'"

echo.
echo Waiting for Axiom services to become ready...
powershell -NoProfile -Command ^
  "$okApi = $false; $okUi = $false; " ^
  "for ($i=0; $i -lt 30; $i++) { " ^
  "  if (-not $okApi) { try { $r = Invoke-WebRequest 'http://127.0.0.1:8000/api/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { $okApi = $true } } catch {} } " ^
  "  if (-not $okUi)  { try { $r = Invoke-WebRequest 'http://127.0.0.1:3000' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { $okUi = $true } } catch {} } " ^
  "  if ($okApi -and $okUi) { break } " ^
  "  Start-Sleep -Seconds 1 " ^
  "} " ^
  "Write-Host ('  Backend API  (8000): ' + ($(if($okApi){'READY'}else{'STARTING (check logs\backend.err.log)'}))) -ForegroundColor $(if($okApi){'Green'}else{'Yellow'}); " ^
  "Write-Host ('  Frontend UI  (3000): ' + ($(if($okUi){'READY'}else{'STARTING (check logs\frontend.err.log)'}))) -ForegroundColor $(if($okUi){'Green'}else{'Yellow'})"

call :SHOW_STATUS
echo.
echo Opening http://localhost:3000 ...
start "" "http://localhost:3000"
echo.
echo Axiom is running silently in the background (no extra windows).
echo   Status : START.bat status
echo   Stop   : START.bat stop
echo.
pause
exit /b 0

:SHOW_STATUS
powershell -NoProfile -Command ^
  "$checks = @(@{Name='Firecrawl   (3002)';Port=3002},@{Name='SearXNG     (8080)';Port=8080},@{Name='Local LLM   (8090)';Port=8090}); " ^
  "foreach ($c in $checks) { " ^
  "  $up = Test-NetConnection 127.0.0.1 -Port $c.Port -InformationLevel Quiet -WarningAction SilentlyContinue; " ^
  "  $label = if ($c.Port -eq 8090 -and -not $up) { 'IDLE (auto-loads on lookup & unloads when idle)' } elseif ($up) { 'RUNNING' } else { 'OFFLINE (fallback active)' }; " ^
  "  $color = if ($up) { 'Green' } elseif ($c.Port -eq 8090) { 'Cyan' } else { 'Yellow' }; " ^
  "  Write-Host ('  ' + $c.Name + ': ' + $label) -ForegroundColor $color " ^
  "}"
exit /b 0

:STOP_ALL
echo Stopping Axiom Backend (8000), Frontend (3000), and Local LLM (8090)...
powershell -NoProfile -Command ^
  "foreach ($p in @(8000, 3000, 8090)) { " ^
  "  Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { " ^
  "    Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue; " ^
  "    Write-Host ('  Stopped PID ' + $_.OwningProcess + ' on port ' + $p) -ForegroundColor Green " ^
  "  } " ^
  "}"
echo Done.
exit /b 0
