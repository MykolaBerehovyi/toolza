@echo off
cd /d "%~dp0"
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
  echo [ERROR] Python not found. Install Python 3 from python.org and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
%PY% toolza_builder.py
if errorlevel 1 (
  echo.
  echo [ERROR] Toolza Builder exited with an error, see the text above.
  pause
)
