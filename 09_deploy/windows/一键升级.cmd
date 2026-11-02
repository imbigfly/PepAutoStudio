@echo off
rem ============================================================
rem  PepEase - Windows/WSL2 one-click upgrade
rem  Double-click this file. Existing calculations are preserved.
rem ============================================================
setlocal
chcp 65001 >nul 2>&1
title PepEase Upgrade

set "HERE=%~dp0"
if not exist "%HERE%upgrade.ps1" (
  echo.
  echo [ERROR] upgrade.ps1 not found next to this file.
  echo         Keep the whole upgrade folder together and try again.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%upgrade.ps1" -NoPause %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo Upgrade exited with code %RC%.
  echo See the messages above.
) else (
  echo Upgrade finished.
)
echo.
pause
endlocal
exit /b %RC%
