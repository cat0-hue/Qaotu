@echo off
rem qsim8 modeling panel launcher (full repo). Double-click to run.
chcp 65001 >nul
set "PYTHONUTF8=1"
setlocal
cd /d "%~dp0..\.."
set "PYTHONPATH=%CD%"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "projects\qsim8\out\panel.py" %*
) else (
  python "projects\qsim8\out\panel.py" %*
)
if errorlevel 1 (
  echo.
  echo [qsim8] panel exited with an error. Press any key to close.
  pause >nul
)
endlocal
