@echo off
rem FAPI-WHACK launcher: double-click to open the FAPI-WHACK window.
rem The first run creates .venv and installs the requirements; later runs
rem reinstall only when requirements.txt changes. With arguments it runs
rem run.py in this console instead, so "start.bat play" works from a terminal.

setlocal
cd /d "%~dp0"
set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"
set "STAMP=.venv\requirements.installed"

if exist "%VENV_PY%" goto install

call :find_python
if not defined PY goto no_python

echo Creating a virtual environment in .venv ...
%PY% -m venv .venv
if errorlevel 1 goto failed

:install
if exist "%STAMP%" (
    fc /b requirements.txt "%STAMP%" >nul 2>&1 && goto run
)
echo Installing requirements, this takes a minute the first time ...
"%VENV_PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt "%STAMP%" >nul

:run
if "%~1"=="" goto window
"%VENV_PY%" run.py %*
exit /b %ERRORLEVEL%

:window
start "" "%VENV_PYW%" run.py gui
exit /b 0

rem Prefer the py launcher: python.org installs it even without "Add to PATH",
rem and "python" may only be the Microsoft Store shortcut.
:find_python
for %%C in ("py -3" "python") do (
    %%~C -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && (
        set "PY=%%~C"
        exit /b 0
    )
)
exit /b 0

:no_python
echo.
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ - tick
echo "Add python.exe to PATH" in the installer - then run this again.
echo.
pause
exit /b 1

:failed
echo.
echo Setup failed - see the messages above. Delete the .venv folder and run
echo this again to start over.
echo.
pause
exit /b 1
