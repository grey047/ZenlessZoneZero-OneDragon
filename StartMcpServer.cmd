@echo off
rem Starts the local backend server (MCP + HTTP, 127.0.0.1:23001) from source
rem with administrator rights. The game itself runs as administrator, so the
rem server must be elevated too, otherwise Windows blocks its mouse and keyboard
rem input to the game. Close the server window to stop the server.
rem --no-sync keeps the launch from touching installed dependencies.

if "%~1"=="elevated" goto run
fltmc >nul 2>&1
if not errorlevel 1 goto run
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'elevated' -Verb RunAs -WindowStyle Minimized"
exit /b

:run
title ZZZ OneDragon MCP server - close this window to stop it
cd /d "%~dp0"
netstat -ano | findstr /r /c:":23001 .*LISTENING" >nul
if not errorlevel 1 (
    echo Port 23001 is already in use: the server seems to be running already.
    pause
    exit /b 1
)
set "VGAMEPAD_SKIP_VIGEMBUS_INSTALL=true"
if not exist ".debug\zzz_od_mcp" mkdir ".debug\zzz_od_mcp"
echo Server is starting. Log: .debug\zzz_od_mcp\main_server.log
echo Close this window to stop the server.
uv run --no-sync --env-file .env python -m zzz_od.backend.entry.server --host 127.0.0.1 --port 23001 > ".debug\zzz_od_mcp\main_server.log" 2>&1
echo Server exited. See the log file for details.
pause
