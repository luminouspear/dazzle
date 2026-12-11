@echo off
rem uninstall.bat - reverses install.bat for dazzle on Windows.
rem
rem install.bat creates only: the .venv folder (deps live inside it)
rem and, at app runtime, per-user data under
rem     %LOCALAPPDATA%\dazzle  and/or  %USERPROFILE%\.local\share\dazzle
rem (settings.json, scene_settings.json, saved visualizations,
rem screenshots). Nothing is written to the registry, Program Files,
rem or the Start Menu, so there is nothing to unregister.
rem
rem This script: 1) closes a running dazzle, 2) removes .venv,
rem 3) optionally removes cached bytecode, 4) optionally removes
rem per-user data. Flat goto-style like install.bat.

setlocal
cd /d "%~dp0"

echo dazzle uninstaller
echo ==================
echo This will remove the virtualenv (.venv) created by install.bat.
echo Your source code and .json scene files are NOT touched unless
rem you answer yes to the data-removal questions below.
echo.

rem ---- 1) close a running dazzle, if any ----
rem Matches only python processes whose command line runs dazzle's
rem main.py, so unrelated python work is never killed.
set FOUND_RUNNING=0
for /f "tokens=*" %%P in ('wmic process where "name='python.exe'" get ProcessId,CommandLine /format:list 2^>nul ^| findstr /i "dazzle"') do (
    set FOUND_RUNNING=1
)
if "%FOUND_RUNNING%"=="1" goto kill_running
goto check_venv

:kill_running
echo A dazzle process appears to be running.
choice /c YN /m "Close it now"
if errorlevel 2 goto check_venv
for /f "tokens=2 delims=," %%P in ('wmic process where "name='python.exe'" get ProcessId,CommandLine /format:csv 2^>nul ^| findstr /i "dazzle"') do (
    taskkill /pid %%P /f >nul 2>&1
)
echo Closed.

:check_venv
rem ---- 2) remove the virtualenv ----
if not exist ".venv" goto no_venv
echo Removing .venv ...
rd /s /q ".venv"
if exist ".venv" goto venv_fail
echo Virtualenv removed.
goto ask_pycache

:no_venv
echo No .venv found (nothing was installed here, or already removed).

:ask_pycache
rem ---- 3) optionally clear cached bytecode ----
choice /c YN /m "Remove cached bytecode (__pycache__) folders too"
if errorlevel 2 goto ask_userdata
echo Clearing __pycache__ ...
for /d /r "%~dp0" %%D in (__pycache__) do rd /s /q "%%D" 2>nul
echo Done.

:ask_userdata
rem ---- 4) optionally remove per-user data ----
rem install.bat never creates these; the APP does at runtime. Removing
rem them erases settings, saved visualizations and screenshots.
rem Windows source runs use %USERPROFILE%\.local\share\dazzle
rem (XDG-style path, see constants.py); frozen exe builds keep their
rem data beside the executable - which is inside this project folder,
rem so no separate path is needed here.
set HAVE_DATA=0
if exist "%USERPROFILE%\.local\share\dazzle" set HAVE_DATA=1
if "%HAVE_DATA%"=="0" goto done_clean
echo.
echo Per-user data found (settings, saved scenes, screenshots):
if exist "%USERPROFILE%\.local\share\dazzle" echo     %USERPROFILE%\.local\share\dazzle
choice /c YN /m "Delete these too"
if errorlevel 2 goto done_clean
if exist "%USERPROFILE%\.local\share\dazzle" rd /s /q "%USERPROFILE%\.local\share\dazzle"
echo User data removed.

:done_clean
echo.
echo dazzle uninstalled. To reinstall later, run install.bat.
endlocal
exit /b 0

:venv_fail
echo ERROR: could not fully remove .venv (a file may be locked).
echo Close any running dazzle and re-run this script.
exit /b 1
