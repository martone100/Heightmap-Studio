@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" call Instalar.cmd
if errorlevel 1 exit /b 1
start "" ".venv\Scripts\pythonw.exe" studio.py

