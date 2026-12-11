@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
    python -B -m backend.ussd --open
) else (
    py -3 -B -m backend.ussd --open
)
if errorlevel 1 pause
