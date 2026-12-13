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
%PY% -m pip install --upgrade pyinstaller
if errorlevel 1 goto fail
%PY% -m PyInstaller --onefile --noconsole --name toolza toolza_gui.py
if errorlevel 1 goto fail
copy /y config.json dist\ >nul
copy /y phrases.json dist\ >nul
echo.
echo DONE: dist\toolza.exe  (config.json and phrases.json are next to it)
pause
exit /b 0
:fail
echo.
echo [ERROR] Build failed, see the text above.
pause
exit /b 1
