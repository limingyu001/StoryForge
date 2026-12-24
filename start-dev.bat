@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "ROOT=%~dp0"
set "BACKEND=%ROOT%backend"
set "FRONTEND=%ROOT%frontend"
set "PY=%BACKEND%\.venv\Scripts\python.exe"

echo ==========================================
echo   StoryForge development environment
echo ==========================================
echo.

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

rem ---- Development environment -------------------------------------------
rem backend/.env is no longer read (see app/core/config.py); inject the dev
rem overrides that are needed for a clean startup here.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if exist "%BACKEND%\bin\resvg.exe" set "RESVG_BIN=%BACKEND%\bin\resvg.exe"

rem The analysis engine shares the unified backend venv. Older checkouts may
rem still have a separate analysis_engine/.venv with the engine packages.
set "ANALYSIS_PY=%PY%"
"%PY%" -c "import importlib.util as u, sys; sys.exit(0 if all(u.find_spec(m) for m in ('cv2','scenedetect','onnxruntime','requests')) else 1)" >nul 2>nul
if errorlevel 1 (
  if exist "%BACKEND%\analysis_engine\.venv\Scripts\python.exe" set "ANALYSIS_PY=%BACKEND%\analysis_engine\.venv\Scripts\python.exe"
)
set "ANALYSIS_PYTHON=%ANALYSIS_PY%"

rem ---- Backend port ------------------------------------------------------
set "BACKEND_PORT=8000"
set "BACKEND_REUSED=0"
call :port_in_use %BACKEND_PORT%
if errorlevel 1 goto :backend_port_ready

call :is_storyforge_backend %BACKEND_PORT%
if not errorlevel 1 (
  set "BACKEND_REUSED=1"
  echo [INFO] Reusing running StoryForge backend on http://127.0.0.1:%BACKEND_PORT%.
  goto :backend_port_ready
)

set "FOUND_PORT="
for %%P in (8001 8002 8003 8004 8005 8006 8007 8008 8009 8010) do (
  if not defined FOUND_PORT (
    call :port_in_use %%P
    if errorlevel 1 (
      set "BACKEND_PORT=%%P"
      set "FOUND_PORT=1"
    )
  )
)
if not defined FOUND_PORT (
  echo [ERROR] Port 8000 is in use by another service and ports 8001-8010 are busy.
  echo         Stop the conflicting service, or change BACKEND_PORT in this script.
  pause
  exit /b 1
)
echo [INFO] Port 8000 is in use by another service; using %BACKEND_PORT% for StoryForge.
:backend_port_ready

rem ---- Frontend port -----------------------------------------------------
set "FRONTEND_PORT=5173"
set "FRONTEND_REUSED=0"
call :port_in_use %FRONTEND_PORT%
if errorlevel 1 goto :frontend_port_ready

rem A previous StoryForge Vite instance can be reused when it proxies to the
rem same backend. Otherwise starting another Vite on top of it would make two
rem dev servers share node_modules/.vite and cause repeated full reloads.
if "%BACKEND_PORT%"=="8000" (
  call :is_storyforge_frontend %FRONTEND_PORT%
  if not errorlevel 1 (
    set "FRONTEND_REUSED=1"
    echo [INFO] Reusing running StoryForge frontend on http://127.0.0.1:%FRONTEND_PORT%.
    goto :frontend_port_ready
  )
)

set "FOUND_PORT="
for %%P in (5180 5181 5182 5183 5184 5185 5186 5187 5188 5189) do (
  if not defined FOUND_PORT (
    call :port_in_use %%P
    if errorlevel 1 (
      set "FRONTEND_PORT=%%P"
      set "FOUND_PORT=1"
    )
  )
)
if not defined FOUND_PORT (
  echo [ERROR] Port 5173 and fallback ports 5180-5189 are all in use.
  echo         Stop the conflicting service, or change FRONTEND_PORT in this script.
  pause
  exit /b 1
)
echo [INFO] Port 5173 is in use; using %FRONTEND_PORT% for StoryForge instead.
:frontend_port_ready

set "CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost:%FRONTEND_PORT%,http://127.0.0.1:%FRONTEND_PORT%"
set "VITE_PROXY_TARGET=http://127.0.0.1:%BACKEND_PORT%"

echo.
if "%BACKEND_REUSED%"=="0" (
  echo [1/3] Starting backend http://127.0.0.1:%BACKEND_PORT% ...
  start "StoryForge Backend" /D "%BACKEND%" cmd /k ""%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port %BACKEND_PORT% --reload --reload-dir app"
) else (
  echo [1/3] Backend already running on http://127.0.0.1:%BACKEND_PORT%.
)

if "%FRONTEND_REUSED%"=="0" (
  echo [2/3] Starting frontend http://127.0.0.1:%FRONTEND_PORT% ...
  start "StoryForge Frontend" /D "%FRONTEND%" cmd /k "npm run dev -- --host 127.0.0.1 --port %FRONTEND_PORT%"
) else (
  echo [2/3] Frontend already running on http://127.0.0.1:%FRONTEND_PORT%.
)

echo [3/3] Waiting for services ...
where curl >nul 2>nul
if errorlevel 1 (
  echo       [INFO] curl was not found; skipping readiness checks.
  goto :open_browser
)

if "%BACKEND_REUSED%"=="1" goto :backend_ready
set /a BACKEND_TRIES=0
:wait_backend
curl -s -f --max-time 1 -o NUL "http://127.0.0.1:%BACKEND_PORT%/api/health" >nul 2>nul
if not errorlevel 1 goto :backend_ready
set /a BACKEND_TRIES+=1
if !BACKEND_TRIES! GEQ 60 goto :backend_timeout
ping -n 2 127.0.0.1 >nul
goto :wait_backend
:backend_ready
echo       Backend is ready.
if "%FRONTEND_REUSED%"=="1" goto :frontend_ready
set /a FRONTEND_TRIES=0
:wait_frontend
curl -s -f --max-time 1 -o NUL "http://127.0.0.1:%FRONTEND_PORT%/" >nul 2>nul
if not errorlevel 1 goto :frontend_ready
set /a FRONTEND_TRIES+=1
if !FRONTEND_TRIES! GEQ 60 goto :frontend_timeout
ping -n 2 127.0.0.1 >nul
goto :wait_frontend
:frontend_ready
echo       Frontend is ready.
goto :open_browser

:backend_timeout
echo       [WARN] Backend did not become ready within 60 seconds.
echo              Check the "StoryForge Backend" window.
if "%FRONTEND_REUSED%"=="1" goto :frontend_ready
set /a FRONTEND_TRIES=0
:wait_frontend_ready
curl -s -f --max-time 1 -o NUL "http://127.0.0.1:%FRONTEND_PORT%/" >nul 2>nul
if not errorlevel 1 goto :frontend_ready
set /a FRONTEND_TRIES+=1
if !FRONTEND_TRIES! GEQ 60 goto :frontend_timeout
ping -n 2 127.0.0.1 >nul
goto :wait_frontend_ready

:frontend_timeout
echo       [WARN] Frontend did not become ready within 60 seconds.
echo              Check the "StoryForge Frontend" window.
goto :summary

:open_browser
start "" "http://127.0.0.1:%FRONTEND_PORT%/"

:summary
echo.
echo ------------------------------------------
echo Backend:  http://127.0.0.1:%BACKEND_PORT%
echo Frontend: http://127.0.0.1:%FRONTEND_PORT%
echo API docs: http://127.0.0.1:%BACKEND_PORT%/docs
echo.
echo Close the "StoryForge Backend" and "StoryForge Frontend" windows to stop.
echo ------------------------------------------
echo.
echo This window will close automatically in 3 seconds.
ping -n 4 127.0.0.1 >nul
exit /b 0

:port_in_use
netstat -ano | findstr /R /C:":%~1 .*LISTENING" >nul 2>nul
if errorlevel 1 exit /b 1
exit /b 0

:is_storyforge_backend
curl -s -f --max-time 2 "http://127.0.0.1:%~1/api/health" 2>nul | findstr /C:"StoryForge API" >nul
exit /b %errorlevel%

:is_storyforge_frontend
curl -s -f --max-time 2 "http://127.0.0.1:%~1/" 2>nul | findstr /I /C:"StoryForge" >nul
exit /b %errorlevel%
