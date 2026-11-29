@echo off
title Telegram Quiz Bot Worker
cd /d "%~dp0"
echo ========================================================
echo   🚀 Launching Telegram Quiz Bot (Standalone Mode)...
echo ========================================================
echo.
.\.venv\Scripts\python.exe bot_service.py
pause

