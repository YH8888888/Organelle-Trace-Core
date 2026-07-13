@echo off
setlocal
cd /d "%~dp0"
title Organelle Trace

if exist ".venv\Scripts\python.exe" goto launch

echo.
echo Organelle Trace first-time setup
echo This happens only once and may take several minutes.
echo.

where py >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_CMD=py -3"
) else (
    where python >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON_CMD=python"
    ) else (
        echo Python was not found.
        echo Install Python 3.11 from python.org and select "Add Python to PATH".
        start "" "https://www.python.org/downloads/windows/"
        pause
        exit /b 1
    )
)

echo Creating the local environment...
%PYTHON_CMD% -m venv .venv
if errorlevel 1 goto failed

echo Installing the analysis engine...
call ".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
call ".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 goto failed

:launch
start "" ".venv\Scripts\pythonw.exe" -m organelle_trace.gui
exit /b 0

:failed
echo.
echo Setup failed. Check the internet connection and the messages above.
pause
exit /b 1
