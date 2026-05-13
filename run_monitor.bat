@echo off
cd /d "%~dp0"
py network_monitor.py
if errorlevel 1 (
  echo.
  echo Failed to start with py. Install Python 3 or add python.exe to PATH.
  pause
)
