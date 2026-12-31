@echo off
chcp 65001 >nul
title Parsa AI
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
set "PY=C:\Users\parsa\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
echo Starting Parsa AI... (keep this window open while using the app; close it to stop the server)
"%PY%" "%~dp0app.py" %*
