@echo off
title PSA Car Controller
cd /d "%~dp0"
set PLAYWRIGHT_BROWSERS_PATH=%~dp0browser
set PYTHONUTF8=1
.venv\Scripts\python.exe starten.py --web-conf %*
pause
