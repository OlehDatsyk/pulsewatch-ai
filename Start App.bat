@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

echo ===========================================================
echo  PulseWatch AI - Starting Up
echo  Real-Time AI Monitoring ^& Incident Intelligence Center
echo  Was made by Oleh Datsyk
echo ===========================================================
echo.

if not exist "app.py" (
    echo [ERROR] app.py was not found in this folder.
    echo Please run this script from inside the pulsewatch-ai project folder.
    pause
    exit /b 1
)
if not exist "requirements.txt" (
    echo [ERROR] requirements.txt was not found in this folder.
    pause
    exit /b 1
)

echo [1/9] Looking for Python...
set "PYCMD="
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 --version >nul 2>nul
    if !ERRORLEVEL!==0 set "PYCMD=py -3"
)
if not defined PYCMD (
    where python >nul 2>nul
    if !ERRORLEVEL!==0 set "PYCMD=python"
)
if not defined PYCMD (
    echo [ERROR] Python was not found on this system.
    echo Please install Python 3.11 or newer from https://www.python.org/downloads/
    echo and make sure "Add Python to PATH" is checked during installation.
    pause
    exit /b 1
)

for /f "tokens=2" %%v in ('%PYCMD% --version 2^>^&1') do set PYVER=%%v
echo       Found Python %PYVER% (%PYCMD%)

for /f "tokens=1,2 delims=." %%a in ("%PYVER%") do (
    set PYMAJOR=%%a
    set PYMINOR=%%b
)
if %PYMAJOR% LSS 3 (
    echo [ERROR] Python 3.11+ is required. Found %PYVER%.
    pause
    exit /b 1
)
if %PYMAJOR%==3 if %PYMINOR% LSS 11 (
    echo [WARNING] Python 3.11+ is recommended. Found %PYVER%. Attempting to continue...
)

REM Use the venv's python.exe directly by FULL PATH for every step below,
REM instead of "call venv\Scripts\activate.bat". This avoids an entire
REM class of Windows activation failures (broken/partial venvs, PowerShell
REM execution-policy issues, odd quoting) - if python.exe itself runs, the
REM rest of this script works, with no separate "activation" step needed.
set "VENV_DIR=%~dp0venv"
set "PYEXE=%VENV_DIR%\Scripts\python.exe"

echo [2/9] Checking virtual environment...
set "NEED_RECREATE=0"
if not exist "%PYEXE%" (
    set "NEED_RECREATE=1"
) else (
    "%PYEXE%" --version >nul 2>nul
    if errorlevel 1 set "NEED_RECREATE=1"
    "%PYEXE%" -m pip --version >nul 2>nul
    if errorlevel 1 set "NEED_RECREATE=1"
)

if "%NEED_RECREATE%"=="1" (
    echo       Existing virtual environment is missing or broken - recreating it...
    if exist "%VENV_DIR%" rmdir /s /q "%VENV_DIR%"
    %PYCMD% -m venv "%VENV_DIR%"
    if not exist "%PYEXE%" (
        echo [ERROR] Failed to create the virtual environment at "%VENV_DIR%".
        echo Try deleting the "venv" folder yourself and running this script again.
        pause
        exit /b 1
    )
    "%PYEXE%" -m ensurepip --upgrade >nul 2>nul
) else (
    echo       Existing virtual environment looks OK.
)

echo [3/9] Verifying the virtual environment's Python interpreter...
"%PYEXE%" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] The virtual environment's Python/pip could not be run.
    echo Delete the "venv" folder in this project and run this script again
    echo so it can be rebuilt from scratch.
    pause
    exit /b 1
)
echo       OK: %PYEXE%

echo [4/9] Upgrading pip...
"%PYEXE%" -m pip install --upgrade pip >nul

echo [5/9] Installing dependencies from requirements.txt (this can take a minute the first time)...
"%PYEXE%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Dependency installation failed. See the errors above.
    pause
    exit /b 1
)

echo [6/9] Checking .env configuration...
if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo       Created .env from .env.example.
    ) else (
        echo       No .env.example found; continuing with default settings.
    )
) else (
    echo       .env already exists - leaving it as is.
)
echo       NOTE: OpenAI / Claude / Gemini API keys are OPTIONAL. Core monitoring,
echo       alerts, incidents, anomaly detection, logs, and the dashboard all work
echo       with no AI provider configured. Add keys to .env later if you want AI
echo       incident analysis, log analysis, and report generation.

echo [7/9] Launching PulseWatch AI (Uvicorn) in a new window...
start "PulseWatch AI - Server" cmd /k ""%PYEXE%" -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload"

echo [8/9] Waiting for the server to become healthy...
set "READY=0"
for /l %%i in (1,1,40) do (
    curl -s -o nul -w "%%{http_code}" http://localhost:8000/api/health > "%TEMP%\pw_health.txt" 2>nul
    set /p HCODE=<"%TEMP%\pw_health.txt"
    if "!HCODE!"=="200" (
        set "READY=1"
        goto :ready
    )
    timeout /t 1 /nobreak >nul
)
:ready
if "%READY%"=="0" (
    echo [WARNING] Server did not respond within 40 seconds. Check the server window for errors.
) else (
    echo       Server is healthy.
)

echo [9/9] Opening the dashboard in your browser...
set "CHROME_PATH="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_PATH=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_PATH=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if defined CHROME_PATH (
    start "" "%CHROME_PATH%" "http://localhost:8000"
) else (
    start "" "http://localhost:8000"
)

echo.
echo ===========================================================
echo  PulseWatch AI is running at http://localhost:8000
echo  Health check:                http://localhost:8000/api/health
echo  WebSocket feed:               ws://localhost:8000/ws/monitoring
echo  Keep the "PulseWatch AI - Server" window open while using the app.
echo  Close that window (or press Ctrl+C inside it) to stop the server.
echo ===========================================================
echo.
pause
