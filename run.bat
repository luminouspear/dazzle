@echo off
rem run.bat - start dazzle using the venv created by install.bat.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo No virtualenv found - run install.bat first.
    exit /b 1
)

".venv\Scripts\python.exe" main.py %*
