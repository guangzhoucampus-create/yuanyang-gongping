@echo off
cd /d "%~dp0"
if exist SwitchDesk.exe (
  start "" "%~dp0SwitchDesk.exe"
  exit /b
)
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -m switchdesk
  pause
  exit /b
)
py -3 -c "import cryptography" >nul 2>nul
if not errorlevel 1 (
  py -3 -m switchdesk
  pause
  exit /b
)
echo Install Python 3.11+ and run these commands in this directory:
echo py -3 -m venv .venv
echo .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
