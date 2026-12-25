@echo off
title Market Terminal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto missing
if not exist "node_modules\lightweight-charts" goto missing
echo Starting. The first start can take a minute or two. Your browser opens by itself.
".venv\Scripts\python.exe" -u server.py --open %*
echo.
echo The terminal has stopped.
pause
exit /b
:missing
echo Some parts are not installed yet. Run setup.bat first.
pause
