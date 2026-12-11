@echo off
rem uninstall.bat - reverses install.bat for dazzle on Windows.
rem
rem install.bat creates only: the .venv folder (deps live inside it)
rem and, at app runtime, per-user data under
rem     %USERPROFILE%\.local\share\dazzle
rem (settings.json, scene_settings.json, saved visualizations,
rem screenshots). Frozen exe builds keep data beside the executable.
rem Nothing is written to the registry, Program Files, or the Start
rem Menu, so there is nothing to unregister.
rem
rem This script: 1) closes running dazzle processes (with permission),
rem 2) removes .venv, 3) optionally removes cached bytecode,
rem 4) optionally removes per-user data. Flat goto-style like
rem install.bat.

setlocal
cd /d "%~dp0"

echo dazzle uninstaller
echo ==================
echo This will remove the virtualenv (.venv) created by install.bat.
echo Your source code and .json scene files are NOT touched unless
echo you answer yes to the data-removal questions below.
echo.

rem ---- 1) find running dazzle processes, offer to close them ----
rem Detection via PowerShell Get-Process Path (wmic is removed on
rem current Windows 11). Matches any process whose executable lives
rem inside THIS dazzle checkout: the app itself AND orphaned audio
rem workers spawned from .venv - both lock .venv files. Unrelated
rem python processes elsewhere are never matched.
set RUNNING_PIDS=
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith('%CD%', 'OrdinalIgnoreCase') } | Select-Object -ExpandProperty Id" 2^>nul`) do (
    call :collect_pid %%P
)

if defined RUNNING_PIDS goto offer_kill
echo No running dazzle processes found.
goto check_venv

:collect_pid
set RUNNING_PIDS=%RUNNING_PIDS% %1
goto :eof

:offer_kill
echo Running dazzle process(es) found:%RUNNING_PIDS%
choice /c YN /m "Close them now"
if errorlevel 2 goto check_venv
for %%P in (%RUNNING_PIDS%) do taskkill /pid %%P /f /t >nul 2>&1
rem /t kills child trees too (audio workers are children).
timeout /t 2 /nobreak >nul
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
