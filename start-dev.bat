@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "ROOT=%~dp0"
set "BACKEND=%ROOT%backend"
set "FRONTEND=%ROOT%frontend"
set "PY=%BACKEND%\.venv\Scripts\python.exe"

echo ==========================================
echo   StoryForge development environment
echo ==========================================
echo.

if not exist "%BACKEND%\.env" (
  echo [ERROR] backend\.env was not found.
  echo         Copy backend\.env.example to backend\.env and set DATABASE_URL first.
  echo.
  pause
  exit /b 1
)

if not exist "%PY%" (
  echo [ERROR] The backend virtual environment was not found: backend\.venv
  echo         Create the venv and install requirements.txt first.
  echo.
  pause
  exit /b 1
)

if not exist "%FRONTEND%\node_modules" (
  echo [ERROR] frontend\node_modules was not found.
  echo         Run: cd frontend
  echo              npm install
  echo.
  pause
  exit /b 1
)

netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul
if not errorlevel 1 echo [INFO] Port 8000 is already in use.

rem If 5173 is taken by another app (for example the asset library dev
rem server), Vite can still bind 0.0.0.0:5173 on Windows while the other app
rem keeps 127.0.0.1:5173, and the browser would open the wrong project.
rem Use a dedicated fallback port instead.
set "FRONTEND_PORT=5173"
netstat -ano | findstr /R /C:":5173 .*LISTENING" >nul
if errorlevel 1 goto frontend_port_ready
echo [INFO] Port 5173 is already in use; using 5180 for StoryForge instead.
set "FRONTEND_PORT=5180"
netstat -ano | findstr /R /C:":5180 .*LISTENING" >nul
if not errorlevel 1 (
  echo [ERROR] Ports 5173 and 5180 are both in use.
  echo         Stop the conflicting service, or change FRONTEND_PORT in this script.
  pause
  exit /b 1
)
:frontend_port_ready

echo.
echo [1/3] Starting backend http://127.0.0.1:8000 ...
start "StoryForge Backend" /D "%BACKEND%" cmd /k ""%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app"

echo [2/3] Starting frontend http://127.0.0.1:%FRONTEND_PORT% ...
start "StoryForge Frontend" /D "%FRONTEND%" cmd /k "npm run dev -- --host 0.0.0.0 --port %FRONTEND_PORT%"

echo [3/3] Waiting for services ...
where curl >nul 2>nul
if errorlevel 1 (
  echo       [INFO] curl was not found; skipping readiness checks.
  goto open_browser
)

set /a BACKEND_TRIES=0
:wait_backend
curl -s --max-time 2 -o NUL "http://127.0.0.1:8000/api/health"
if not errorlevel 1 goto backend_ready
set /a BACKEND_TRIES+=1
if %BACKEND_TRIES% GEQ 60 goto backend_timeout
ping -n 2 127.0.0.1 >nul
goto wait_backend

:backend_ready
echo       Backend is ready.

:wait_frontend
set /a FRONTEND_TRIES=0
:wait_frontend_loop
curl -s --max-time 2 -o NUL "http://127.0.0.1:%FRONTEND_PORT%/"
if not errorlevel 1 goto frontend_ready
set /a FRONTEND_TRIES+=1
if %FRONTEND_TRIES% GEQ 60 goto frontend_timeout
ping -n 2 127.0.0.1 >nul
goto wait_frontend_loop

:frontend_ready
echo       Frontend is ready.
goto open_browser

:backend_timeout
echo       [WARN] Backend did not become ready within 60 seconds.
echo              Check the "StoryForge Backend" window.
goto wait_frontend

:frontend_timeout
echo       [WARN] Frontend did not become ready within 60 seconds.
echo              Check the "StoryForge Frontend" window.
goto summary

:open_browser
start "" "http://127.0.0.1:%FRONTEND_PORT%/"

:summary
echo.
echo ------------------------------------------
echo Backend:  http://127.0.0.1:8000
echo Frontend: http://127.0.0.1:%FRONTEND_PORT%
echo API docs: http://127.0.0.1:8000/docs
echo.
echo Close the "StoryForge Backend" and "StoryForge Frontend" windows to stop.
echo ------------------------------------------
echo.
echo This window will close automatically in 8 seconds.
ping -n 9 127.0.0.1 >nul
exit /b 0