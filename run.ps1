# Run Streamlit using the virtual environment
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  Launching Telegram Quiz Bot Admin Dashboard..." -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
& ".\.venv\Scripts\streamlit.exe" run app.py

