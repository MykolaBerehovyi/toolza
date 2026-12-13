@echo off
cd /d "%~dp0"
pip install pyinstaller
pyinstaller --onefile --name toolza toolza.py
copy /y config.json dist\ >nul
copy /y phrases.json dist\ >nul
echo Готово: dist\toolza.exe (config.json и phrases.json лежат рядом)
pause
