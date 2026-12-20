@echo off
rem Cutroom Local: run on the OLD PC. Packs everything into a CutroomMove folder on your USB / external drive.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pack_for_new_pc.ps1"
echo.
pause
