@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip --disable-pip-version-check install -q -r requirements.txt
if errorlevel 1 goto failed
if not exist "config.py" copy /Y "config.example.py" "config.py" >nul
".venv\Scripts\python.exe" main.py
if errorlevel 1 goto failed
exit /b 0

:failed
echo See the error above and check README.md.
pause
exit /b 1
