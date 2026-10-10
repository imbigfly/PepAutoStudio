@echo off
rem ============================================================
rem  ITIM-2 MD - Windows/WSL2 one-click deploy
rem  Double-click this file. Nothing else to do.
rem ============================================================
setlocal
chcp 65001 >nul 2>&1
title ITIM-2 MD Deploy

set "HERE=%~dp0"
if not exist "%HERE%deploy.ps1" (
  echo.
  echo [ERROR] deploy.ps1 not found next to this file.
  echo         Keep the whole kit folder together and try again.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%deploy.ps1"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo Deploy exited with code %RC%.
  echo See the messages above.
  echo.
  pause
)
endlocal
