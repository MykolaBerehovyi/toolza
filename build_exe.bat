@echo off
cd /d "%~dp0"
pip install pyinstaller
pyinstaller --onefile --noconsole --name toolza toolza_gui.py
copy /y config.json dist\ >nul
copy /y phrases.json dist\ >nul
echo Готово: dist\toolza.exe (config.json и phrases.json лежат рядом)
pause
