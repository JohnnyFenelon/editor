@echo off
REM Double-click to launch BeatCut Studio (dev mode).
REM Starts Vite + the Rust host, which auto-starts the Python engine.
cd /d "%~dp0desktop"
echo Starting BeatCut Studio... (first launch may take a moment)
call npm run tauri dev
echo.
echo BeatCut Studio closed. Press any key to exit.
pause >nul
