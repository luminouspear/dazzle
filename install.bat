@echo off
rem install.bat - one-shot setup for dazzle on Windows.
rem
rem Picks the newest supported Python (3.14 down to 3.10), creates
rem .venv with it, installs requirements, and prints the run command.
rem Written in flat goto-style: nested if/for blocks with parentheses
rem in their bodies are notoriously fragile in cmd.exe.

setlocal

cd /d "%~dp0"

set PYVER=
set PYCMD=

rem ---- find the newest installed Python we support (3.14..3.10) ----
py -3.14 -c "pass" >nul 2>&1
if not errorlevel 1 set PYVER=3.14& set PYCMD=py -3.14
if defined PYCMD goto have_python

py -3.13 -c "pass" >nul 2>&1
if not errorlevel 1 set PYVER=3.13& set PYCMD=py -3.13
if defined PYCMD goto have_python

py -3.12 -c "pass" >nul 2>&1
if not errorlevel 1 set PYVER=3.12& set PYCMD=py -3.12
if defined PYCMD goto have_python

py -3.11 -c "pass" >nul 2>&1
if not errorlevel 1 set PYVER=3.11& set PYCMD=py -3.11
if defined PYCMD goto have_python

py -3.10 -c "pass" >nul 2>&1
if not errorlevel 1 set PYVER=3.10& set PYCMD=py -3.10
if defined PYCMD goto have_python

rem ---- fall back to whatever 'python' is, but only if compatible ----
python -c "import sys; sys.exit(0 if sys.version_info.major==3 and 10 <= sys.version_info.minor <= 14 else 1)" >nul 2>&1
if not errorlevel 1 set PYVER=python& set PYCMD=python
if defined PYCMD goto have_python

echo.
echo ERROR: no suitable Python found.
echo.
echo dazzle needs Python 3.10-3.14. Install it with:
echo     py install 3.14
echo or download it from python.org, then re-run this script.
exit /b 1

:have_python
echo Using Python %PYVER%.

rem ---- create the venv ----
if exist ".venv\Scripts\python.exe" goto check_venv
echo Creating virtualenv at .venv ...
%PYCMD% -m venv .venv
if errorlevel 1 goto venv_fail
goto check_venv

:venv_fail
echo ERROR: venv creation failed.
exit /b 1

:check_venv
rem ---- sanity check: the venv python must also be supported ----
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info.major==3 and sys.version_info.minor <= 14 else 1)" >nul 2>&1
if errorlevel 1 goto bad_venv
goto install_deps

:bad_venv
echo ERROR: the existing .venv was built with an unsupported Python.
echo dazzle's dependencies cannot install there.
echo Fix: delete the .venv folder and re-run this script.
exit /b 1

:install_deps
echo Installing requirements - this can take a minute ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
if exist "requirements.lock.txt" goto locked_install
echo requirements.lock.txt not found - using loose requirements.txt.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto pip_fail
goto done

:locked_install
echo Installing from locked dependency set...
".venv\Scripts\python.exe" -m pip install -r requirements.lock.txt
if errorlevel 1 goto pip_fail
goto done

:pip_fail
echo.
echo ERROR: dependency install failed. If the log mentions winsdk
echo or "No matching distribution", the venv's Python is too new:
echo delete .venv and re-run this script.
exit /b 1

:done
rem ---- best-effort: Windows now-playing (winrt-* family) ----
rem Never fatal: missing it only disables the now-playing feature.
".venv\Scripts\python.exe" -m pip install winrt-runtime winrt-Windows.Media.Control >nul 2>&1
if not errorlevel 1 goto winrt_ok
echo NOTE: optional now-playing metadata packages could not be
echo installed - dazzle runs fine without them; song info in the
echo HUD will just be unavailable.
goto finish

:winrt_ok
echo Optional now-playing support installed.

:finish
echo.
echo Done. Start dazzle with:
echo     run.bat
echo or:
echo     .venv\Scripts\python main.py
endlocal
