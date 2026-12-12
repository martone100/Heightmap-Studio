@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || exit /b 1
)
if exist ".wheels\numpy-2.3.5-*.whl" (
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links .wheels -r requirements-build.txt
) else (
  ".venv\Scripts\python.exe" -m pip install -r requirements-build.txt
)
exit /b %errorlevel%

