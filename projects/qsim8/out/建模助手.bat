@echo off
rem qsim8 modeling panel launcher (out/ only, intranet machine).
chcp 65001 >nul
set "PYTHONUTF8=1"
setlocal
cd /d "%~dp0"
python panel.py %*
if errorlevel 1 (
  echo.
  echo [qsim8] panel exited with an error. Press any key to close.
  pause >nul
)
endlocal
