@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

rem 选择可用的 Python 3.12 解释器：优先 py launcher，其次 PATH 中的 python
set "PY="
where py >nul 2>&1
if !errorlevel!==0 (
    py -3.12 -c "import sys; assert sys.version_info[:2]==(3,12)" >nul 2>&1
    if !errorlevel!==0 set "PY=py -3.12"
)
if not defined PY (
    where python >nul 2>&1
    if !errorlevel!==0 (
        python -c "import sys; assert sys.version_info[:2]==(3,12)" >nul 2>&1
        if !errorlevel!==0 set "PY=python"
    )
)
if not defined PY (
    echo Python 3.12 was not found. Install it from https://www.python.org/downloads/ and make sure "py -3.12 --version" works.
    pause
    exit /b 1
)

echo Using interpreter: !PY!
echo Installing dependencies...
!PY! -m pip install -q -e .
if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
)
echo.
echo Optional capabilities are NOT installed by this basic setup:
echo   !PY! -m pip install -e .[ocr-windows]   Windows OCR
echo   !PY! -m pip install -e .[pdf2docx]      PDF to Word
echo   !PY! -m pip install -e .[formula]       local formula model
echo Check the capability matrix in the web UI to see what is available.
echo.

set "SHOW_HOST=%CONVERT_HOST%"
if "%SHOW_HOST%"=="" set "SHOW_HOST=127.0.0.1"
if /i "%SHOW_HOST%"=="0.0.0.0" set "SHOW_HOST=127.0.0.1"
set "SHOW_PORT=%CONVERT_PORT%"
if "%SHOW_PORT%"=="" set "SHOW_PORT=8000"
echo Starting: http://%SHOW_HOST%:%SHOW_PORT%
!PY! main.py
pause
