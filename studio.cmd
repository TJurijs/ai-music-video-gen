@echo off
if not exist "%~dp0backend\.venv\Scripts\python.exe" (
  echo Run start.bat first to install the studio environment. 1>&2
  exit /b 1
)
"%~dp0backend\.venv\Scripts\python.exe" "%~dp0studio.py" %*
