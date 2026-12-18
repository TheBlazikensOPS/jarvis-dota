@echo off
chcp 65001 >nul
title J.A.R.V.I.S. - Dota 2 Voice Assistant
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [Jarvis] Создаю виртуальное окружение Python...
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\python.exe run_jarvis.py
pause
