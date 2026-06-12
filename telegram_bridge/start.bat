@echo off
cd /d "%~dp0\.."
python -m telegram_bridge.bot
pause
