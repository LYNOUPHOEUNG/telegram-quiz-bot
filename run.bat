@echo off
title Telegram Quiz Bot Admin Dashboard
cd /d "%~dp0"
echo ========================================================
echo   🚀 Launching Telegram Quiz Bot Admin Dashboard...
echo   🌐 Web Dashboard: http://localhost:8501
echo ========================================================
echo.
.\.venv\Scripts\streamlit.exe run app.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Failed to start Streamlit. Press any key to exit...
    pause >nul
)
