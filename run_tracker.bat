@echo off
setlocal
cd /d "I:\Project\job_tracker"

if not exist ".env" (
    echo [ERROR] .env file not found in %CD%
    pause
    exit /b 1
)

for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="PYTHON_EXE" set "PYTHON_EXE=%%~B"
)

if not defined PYTHON_EXE (
    echo [ERROR] PYTHON_EXE is not set in .env
    pause
    exit /b 1
)

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python executable not found at:
    echo %PYTHON_EXE%
    echo.
    pause
    exit /b 1
)

echo Running Job Tracker with: %PYTHON_EXE%
"%PYTHON_EXE%" -m src.orchestrator

echo.
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Script exited with error code %ERRORLEVEL%.
) else (
    echo [OK] Sync finished successfully.
)
pause