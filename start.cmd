@echo off
title Ladestopp
cd /d "%~dp0"
.venv\Scripts\python.exe -m ladestopp %*
pause
