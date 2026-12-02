@echo off
rem  Mono launcher - double-click me.
cd /d "%~dp0"

where python >nul 2>&1 || (
  echo Python was not found. Install it from https://python.org and tick "Add python.exe to PATH".
  pause & exit /b 1
)

rem  pythonw = no console window behind the app
where pythonw >nul 2>&1 && (start "" pythonw mono.py & exit /b 0)
python mono.py
if errorlevel 1 pause
