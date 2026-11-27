@echo off
rem Qaotu modeling panel launcher (projects/Qaotu/src).
chcp 65001 >nul
set "PYTHONUTF8=1"
setlocal
set "PROJECT_ROOT=%~dp0..\.."
set "REPO=%~dp0..\..\.."
set "PYTHONPATH=%PROJECT_ROOT%"
cd /d "%REPO%"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "%~dp0out\panel.py" %*
) else (
  python "%~dp0out\panel.py" %*
)
if errorlevel 1 (
  echo.
  echo [Qaotu] panel exited with an error. Press any key to close.
  pause >nul
)
endlocal
