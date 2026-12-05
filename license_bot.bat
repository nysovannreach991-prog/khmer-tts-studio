@echo off
title Mr.Reach Dubber Ultimate - License Bot
cd /d "%~dp0"
:loop
python license_bot.py %*
echo.
echo Bot stopped - restarting in 10 seconds (close this window to stop)
timeout /t 10 >nul
goto loop
