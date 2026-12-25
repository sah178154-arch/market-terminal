@echo off
title Market Terminal setup
cd /d "%~dp0"
echo This installs the exact package versions listed in requirements.lock and package-lock.json
echo into this folder only. It needs uv and Node.js, and about 400 MB.
where uv >nul 2>nul || (echo. & echo uv is missing. Get it from https://docs.astral.sh/uv/ then run this again. & pause & exit /b)
where node >nul 2>nul || (echo. & echo Node.js is missing. Get it from https://nodejs.org then run this again. & pause & exit /b)
choice /m "Install now"
if errorlevel 2 exit /b
if not exist ".venv" uv venv --python 3.13 .venv || goto failed
uv pip install --compile-bytecode --python .venv\Scripts\python.exe --require-hashes -r requirements.lock || goto failed
call npm ci --ignore-scripts --no-audit --no-fund || goto failed
echo.
echo Optional: freqtrade checks the strategy tester, docling reads PDF reports. Together about 3 GB.
choice /m "Install these two as well"
if errorlevel 2 goto done
if not exist ".venv-freqtrade" uv venv --python 3.13 .venv-freqtrade || goto failed
uv pip install --python .venv-freqtrade\Scripts\python.exe --require-hashes -r tools\freqtrade.lock || goto failed
if not exist ".venv-docling" uv venv --python 3.13 .venv-docling || goto failed
uv pip install --python .venv-docling\Scripts\python.exe --require-hashes -r tools\docling.lock || goto failed
.venv-docling\Scripts\python.exe tools\get_models.py || goto failed
:done
echo Done. Now run start.bat
pause
exit /b
:failed
echo Setup did not finish. Read the message above.
pause
