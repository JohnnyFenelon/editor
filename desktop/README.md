# BeatCut Studio — desktop shell (Tauri + React)

The cross-platform UI for BeatCut. It is a thin client: all media work happens
in the Python **engine sidecar** ([../server.py](../server.py)), which the Rust
host spawns on startup and the frontend talks to over `http://127.0.0.1:8765`.

```
desktop/
  src/                 React + TS three-panel UI
    engine.ts          typed client for the Python engine
    App.tsx            library · canvas+zoom · properties · timeline
  src-tauri/           Rust host (spawns the Python sidecar)
    src/main.rs        launches `python -m beatcut.server`, kills on exit
```

## Prerequisites
- **Node 18+** (this box: v24 ✓)
- **Rust toolchain** — `cargo` (this box: NOT installed). Install via
  <https://rustup.rs>, then `cargo --version` should work.
- **Python 3.11+** with the engine deps (`pip install -r ../requirements.txt`)
- **ffmpeg / ffprobe** on PATH (this box: ffmpeg 8.1 ✓)

## Run (dev)
```bash
cd desktop
npm install
npm run tauri dev      # starts Vite + Rust host; host auto-launches the engine
```
You can also run the engine standalone for testing without the desktop shell:
```bash
cd ..                  # the dir containing the `beatcut` package
python -m beatcut.server --port 8765
curl http://127.0.0.1:8765/health
```

## Packaging note
For a distributable, freeze the engine with PyInstaller and register it as a
Tauri *sidecar binary* (instead of `python -m beatcut.server` in `main.rs`) so
end users don't need a Python install. Add an `icons/icon.png` before bundling.
