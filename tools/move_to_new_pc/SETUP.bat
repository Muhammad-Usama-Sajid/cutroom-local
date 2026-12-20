@echo off
rem Cutroom Local: run on the NEW PC, from inside the CutroomMove folder. Installs and restores everything.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_new_pc.ps1"
echo.
pause
