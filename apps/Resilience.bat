@echo off
rem Actualic Resilience, in Windows Terminal when it's installed.
setlocal
where wt >nul 2>&1
if not errorlevel 1 if not defined WT_SESSION if not "%~1"=="here" (
    start "" wt -M --title "Actualic Resilience" cmd /c "%~f0" here %*
    exit /b 0
)
cd /d "%~dp0.."
if "%~1"=="here" shift /1
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=py -3.14"
%PY% -c "import textual, numpy, psutil" >nul 2>&1
if errorlevel 1 (
    echo Resilience needs a few packages. Run:
    echo   py -3.14 -m pip install -r requirements.txt
    pause
    exit /b 1
)
%PY% -m resilience %1 %2 %3 %4 %5 %6
if errorlevel 1 pause
