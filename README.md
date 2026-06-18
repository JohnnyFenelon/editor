# BeatCut Studio

A cross-platform, template-first video editor. A thin Tauri + React desktop
shell drives a Python ffmpeg engine, with live preview, drag-and-drop timeline
editing, and beat-synced auto-cuts.

## Architecture
```
React UI (desktop/)  ──HTTP/JSON──>  Python engine (server.py)  ──>  ffmpeg
   Tauri host spawns the engine as a local sidecar (port 8765)
```
- **Engine (Python, stdlib HTTP):** `server.py`, `project.py`, `compile.py`,
  `timeline.py`, `assemble.py`, `audio.py`, `video.py`, `tools.py`
- **Desktop shell (Tauri + React/TS):** `desktop/`
- **Design doc:** [DESIGN.md](DESIGN.md)

## Features (v1.0)
- Two modes: **Beat-sync** (music-driven auto-cuts) and **Timeline**
  (traditional editing that keeps each clip's own audio)
- Live preview with real playback + audio; HEVC files fall back to an auto-built
  H.264 proxy
- Drag-and-drop timeline, per-clip trim and crop/zoom, color grades
- Separate / remove / replace audio, add your own audio track, audio-only export
- Razor split (video + audio), zoomable + scrollable timeline

## Prerequisites
- Node 18+, Rust (`cargo`), Python 3.11+, and `ffmpeg`/`ffprobe` on `PATH`

## Run (dev)
```bash
cd desktop
npm install
npm run tauri dev    # starts Vite + the Rust host, which launches the engine
```
Engine standalone: `python -m beatcut.server --port 8765` (from the parent dir).
See [desktop/README.md](desktop/README.md) for details.
