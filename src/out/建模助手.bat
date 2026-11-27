@echo off
rem Qaotu modeling panel launcher (out/ only, intranet machine).
chcp 65001 >nul
set "PYTHONUTF8=1"
setlocal
cd /d "%~dp0"
python panel.py %*
if errorlevel 1 (
  echo.
  echo [Qaotu] panel exited with an error. Press any key to close.
  pause >nul
)
endlocal
