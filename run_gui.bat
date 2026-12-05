@echo off
title Mr.Reach Dubber Ultimate
cd /d "%~dp0"
echo Starting Mr.Reach Dubber Ultimate ... please wait, do not close this window.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1"
if errorlevel 1 pause
