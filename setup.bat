@echo off
rem Creates .venv with Python 3.13, then runs automate\setup_env.py inside it.
rem Usage: setup.bat [--check] [--tools] [--skip-native] [--rebuild-native]
rem Set FDRIVE_VENV to use an existing virtual environment folder.
setlocal
cd /d "%~dp0"
set "VENV=.venv"
if defined FDRIVE_VENV set "VENV=%FDRIVE_VENV%"
if exist "%VENV%\Scripts\python.exe" goto run
if "%~1"=="--check" goto no_venv
py -3.13 -c "import sys" >nul 2>nul
if errorlevel 1 goto no_python
echo [setup] Creating %VENV% with Python 3.13...
py -3.13 -m venv "%VENV%"
if errorlevel 1 goto failed
:run
"%VENV%\Scripts\python.exe" "automate\setup_env.py" %*
set "RESULT=%errorlevel%"
goto done
:no_venv
echo [setup] No virtual environment found in "%VENV%". Run setup.bat without --check first.
goto failed
:no_python
echo [setup] 64-bit Python 3.13 with the "py" launcher is required.
echo [setup] Install it from https://www.python.org/downloads/ and run setup.bat again.
:failed
set "RESULT=1"
:done
rem Keep the window open when started by double-click without arguments.
if "%~1"=="" pause
exit /b %RESULT%
