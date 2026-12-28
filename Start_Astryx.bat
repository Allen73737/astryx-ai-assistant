@echo off
title ASTRYX OMEGA (Mark V) — Sovereign AI Command Center
cd /d "c:\My_Project\Astryx"

rem Clear editor environmental overrides so Electron launches properly
set ELECTRON_RUN_AS_NODE=

echo ====================================================================
echo   ASTRYX OMEGA (MARK V) — HYPER-MEMORY, 56 TOOLS, VISION ^& SWARM
echo ====================================================================

echo [1/3] Cleaning any stale process on port 8002...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8002 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul

echo [2/3] Booting Astryx Omega Neural Core...
start "Astryx Omega Neural Core" /min "backend\.venv\Scripts\python.exe" backend\main.py

echo [2/3] Waiting for Neural Core health handshake...
powershell -NoProfile -Command "for ($i=0; $i -lt 60; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8002/health' -TimeoutSec 1 -UseBasicParsing; if ($r.StatusCode -eq 200) { Write-Host 'Neural Core ONLINE!'; break } } catch { Start-Sleep -Milliseconds 500 } }"

echo [3/3] Launching Astryx Omega Holographic Command Deck...
npm run dev
