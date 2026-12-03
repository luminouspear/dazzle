@echo off
rem install.bat - one-shot setup for dazzle on Windows.
rem
rem Picks the newest supported Python (3.13 down to 3.10), creates
rem .venv with it, installs requirements, and prints the run command.
rem Avoids the "python resolves to the newest release" trap: dazzle's
rem dependency set (winsdk, numpy) has no wheels for Python 3.14+.

setlocal enabledelayedexpansion

cd /d "%~dp0"

set PYVER=
set PYCMD=

rem ---- find the newest installed Python we support (3.13..3.10) ----
for %%v in (3.14 3.13 3.12 3.11 3.10) do (
    if not defined PYCMD (
        py -%%v -c "import sys; sys.exit(0)" >nul 2>&1
        if not errorlevel 1 (
            set PYVER=%%v
            set PYCMD=py -%%v
        )
    )
)

rem ---- fall back to whatever 'python' is, but only if compatible ----
if not defined PYCMD (
    python -c "import sys; sys.exit(0 if sys.version_info.major==3 and sys.version_info.minor<=14 and sys.version_info.minor>=10 else 1)" >nul 2>&1
    if not errorlevel 1 (
        set PYVER=python
        set PYCMD=python
    )
)

if not defined PYCMD (
    echo.
    echo ERROR: no suitable Python found.
    echo.
    echo dazzle needs Python 3.10-3.14. Install it with:
    echo     py install 3.14
    echo (or download from python.org), then re-run this script.
    exit /b 1
)

echo Using Python %PYVER%.

rem ---- create the venv ----
if exist ".venv\Scripts\python.exe" (
    echo .venv already exists - leaving it in place ^(delete the
    echo folder to force a rebuild^).
) else (
    echo Creating virtualenv at .venv ...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo ERROR: venv creation failed.
        exit /b 1
    )
)

rem ---- sanity check: the venv python must also be supported ----
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info.major==3 and sys.version_info.minor<=14 else 1)" >nul 2>&1
if errorlevel 1 (
    echo ERROR: the existing .venv was built with an unsupported
    echo Python ^(3.14+^). dazzle's dependencies cannot install there.
    echo Fix: delete the .venv folder and re-run this script.
    exit /b 1
)

rem ---- install dependencies ----
echo Installing requirements ^(this can take a minute^) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
if exist "requirements.lock.txt" (
    echo Installing from locked dependency set...
    ".venv\Scripts\python.exe" -m pip install -r requirements.lock.txt
) else (
    echo requirements.lock.txt not found - using loose requirements.txt.
    echo ^(Consider generating the lock: see requirements.in header.^)
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 (
    echo.
    echo ERROR: dependency install failed. If the log mentions winsdk
    echo or "No matching distribution", the venv's Python is too new:
    echo delete .venv and re-run this script.
    exit /b 1
)

echo.
echo Done. Start dazzle with:
echo     .venv\Scripts\python main.py
echo.
echo ^(or: run.bat, if present^)
endlocal
