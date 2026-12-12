@echo off
rem Starts the OneDragon GUI from source with administrator rights.
rem The game itself runs as administrator, so the automation must be elevated
rem too, otherwise Windows blocks its mouse and keyboard input to the game.
rem --no-sync keeps the launch from touching installed dependencies.

if "%~1"=="elevated" goto run
fltmc >nul 2>&1
if not errorlevel 1 goto run
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'elevated' -Verb RunAs"
exit /b

:run
cd /d "%~dp0"
set "VGAMEPAD_SKIP_VIGEMBUS_INSTALL=true"
uv run --no-sync --env-file .env src\zzz_od\gui\app.py
if errorlevel 1 pause
