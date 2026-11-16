@echo off
cd /d "%~dp0"
echo Installing dependencies...
py -3.12 -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
)
set "SHOW_HOST=%CONVERT_HOST%"
if "%SHOW_HOST%"=="" set "SHOW_HOST=127.0.0.1"
if /i "%SHOW_HOST%"=="0.0.0.0" set "SHOW_HOST=127.0.0.1"
set "SHOW_PORT=%CONVERT_PORT%"
if "%SHOW_PORT%"=="" set "SHOW_PORT=8000"
echo Starting: http://%SHOW_HOST%:%SHOW_PORT%
py -3.12 main.py
pause
