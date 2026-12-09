@echo off
cd /d "%~dp0"
python -c "import aiogram, aiohttp_socks" >nul 2>&1 || python -m pip install -r requirements.txt
python main.py
pause
