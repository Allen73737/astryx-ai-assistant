@echo off
title Starting Astryx (JARVIS-X)...
cd /d "c:\My_Project\Jarvis"
rem Editors (VS Code, Antigravity) export this; it makes Electron run as plain Node and crash.
set ELECTRON_RUN_AS_NODE=
echo Stopping any orphaned backend processes...
powershell -NoProfile -Command "Get-Process -Name python*, uvicorn* -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*Jarvis*' } | Stop-Process -Force -ErrorAction SilentlyContinue"
rem The venv launcher's real interpreter lives outside the project folder, so also free the port directly.
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8002 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul
echo Starting Astryx (the desktop app starts and manages the backend)...
npm run start:all
