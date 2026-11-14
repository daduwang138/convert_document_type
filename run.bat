@echo off
cd /d "%~dp0"
echo Installing dependencies...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
)
echo Starting: http://127.0.0.1:8000
python main.py
pause
