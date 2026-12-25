@echo off
cd /d "%~dp0"
title Enchanted Class Notebook

if not exist venv (
  echo Setting up for the first time, please wait...
  py -3.12 -m venv venv 2>nul
  if not exist venv (
    py -3.11 -m venv venv 2>nul
  )
  if not exist venv (
    python -m venv venv
  )
  if not exist venv (
    echo.
    echo Python was not found. Please install Python 3.12 first.
    pause
    exit /b
  )
  call venv\Scripts\activate
  pip install -r requirements.txt
) else (
  call venv\Scripts\activate
)

start "" cmd /c "timeout /t 6 >nul & start http://localhost:8000"
if exist cloud_url.txt set /p CLOUD_DB_URL=<cloud_url.txt
uvicorn server:app --host 0.0.0.0 --port 8000
pause
