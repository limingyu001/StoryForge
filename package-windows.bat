@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "ROOT=%~dp0"
set "PACKAGER=%ROOT%scripts\package-windows.mjs"

echo ==========================================
echo   StoryForge Windows package builder
echo ==========================================
echo.

where node >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Node.js was not found in PATH.
  echo         Install Node.js 24+ and try again.
  echo.
  pause
  exit /b 1
)

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python was not found in PATH.
  echo         Install Python 3.12 and try again.
  echo.
  pause
  exit /b 1
)

if not exist "%PACKAGER%" (
  echo [ERROR] Packaging script was not found: scripts\package-windows.mjs
  echo.
  pause
  exit /b 1
)

echo Running: node scripts\package-windows.mjs %*
echo.
node "%PACKAGER%" %*
if errorlevel 1 (
  echo.
  echo [ERROR] Packaging failed. See messages above.
  echo.
  pause
  exit /b 1
)

echo.
echo Packaging completed. Installer is under build\phase4\release\.
echo.
endlocal
exit /b 0
