# BeatCut Studio — Next-Generation Template-First Editor

> Design spec for evolving the current `beatcut` beat-sync tool into a cross-platform,
> template-first video editor with a professional three-panel workflow.

---

## 1. Where we start from

The existing codebase is small but the *engine* is the keeper:

| Module | What it does today | Role in the new app |
|---|---|---|
| [`audio.py`](audio.py) | librosa beat grid (`BeatGrid`, `detect_beats`) | **Beat-sync service** — powers beat markers, music-driven cuts |
| [`assemble.py`](assemble.py) | ffmpeg `filter_complex` builder, 56 transitions, 6 grades | **Render core** — becomes the export/compositor backend |
| [`video.py`](video.py) | `ffprobe` clip inspection | **Media ingest / metadata** |
| [`tools.py`](tools.py) | ffmpeg presence checks | **Runtime preflight** |
| [`app.py`](app.py) | Tkinter form UI | **Replaced** — cannot host canvas/timeline/DnD |

**Strategy: keep the engine, replace the shell.** The form-based "pick options → Generate" flow becomes a non-destructive, real-time editing surface where the same ffmpeg graph is generated from a live project document.

---

## 2. Architecture

A **thin client / fat engine** split keeps the heavy media work in a language with mature codecs (Python/ffmpeg, already proven here) while the UI lives in a web stack that can do CapCut-grade interaction.

```
┌─────────────────────────────────────────────────────────┐
│  UI shell  —  Tauri (Rust host) + React/TypeScript        │
│  · three-panel layout · timeline · canvas · DnD           │
└───────────────▲───────────────────────┬──────────────────┘
                │  IPC (JSON commands)   │  preview frames
                │                        ▼
┌───────────────┴──────────────────────────────────────────┐
│  Engine service  —  Python (existing core, extended)      │
│  · Project model  · Beat service (audio.py)               │
│  · Preview compositor (GPU)  · Export (assemble.py → graph)│
│  · AI workers: silence-removal, captions, reframe          │
└───────────────────────────────────────────────────────────┘
```

**Stack recommendation: Tauri + React + a Python sidecar.**
- *Tauri over Electron*: ~10× smaller binaries, native file-system perf for large media, Rust host for the hot preview path. Ships on Windows/macOS/Linux from one codebase.
- *Python sidecar*: reuses `audio.py`/`assemble.py`/`video.py` verbatim and gives first-class access to the AI ecosystem (whisper for captions, demucs/pyannote for speaker diarization, librosa for beats). Launched as a child process; the UI talks to it over a local socket.
- *Preview path*: real-time playback is **not** ffmpeg-per-frame. Use a GPU compositor (`wgpu` in the Rust host, or `mpv`/libplacebo) that renders the timeline at the playhead; ffmpeg's `filter_complex` (the [`assemble.py`](assemble.py) graph) is reserved for final export, where it already excels.

> Alternative if the team is JS-only: Electron + WebCodecs/WebGL preview + ffmpeg.wasm for light tasks, native ffmpeg for export. Lower performance ceiling, faster ramp.

### Core data model — the Project Document
Everything is non-destructive JSON. The export step compiles this into the ffmpeg graph that [`assemble.py`](assemble.py) already knows how to emit.

```jsonc
{
  "format": { "w": 1080, "h": 1920, "fps": 30 },     // 9:16, 16:9, 1:1, 4:5
  "template": "trend.punchy-captions.v2",            // null for blank project
  "media": [ { "id": "m1", "path": "...", "probe": {…} } ],
  "tracks": [
    { "kind": "video", "clips": [ { "media": "m1", "in": 0.0, "out": 3.2,
        "transform": { "scale": 1.4, "x": 60, "y": -20 },   // ← zoom panel writes here
        "effects": ["blur:region", "grade:cinematic"],
        "keyframes": { "scale": [[0,1.0],[1.5,1.4]] } } ] },
    { "kind": "audio", "clips": [ … ], "beatGrid": "ref:bg1" },
    { "kind": "text",  "clips": [ … ] },
    { "kind": "caption", "auto": true, "speakers": ["A","B"] }
  ],
  "beatGrids": { "bg1": { "bpm": 128, "beats": [...] } }   // from audio.py
}
```

---

## 3. Three-panel layout

```
┌──────────┬───────────────────────────┬──────────────┐
│ LEFT     │       PREVIEW CANVAS       │ RIGHT        │
│ Library  │   (9:16 / 16:9 / 1:1)      │ Properties   │
│          │                            │ (contextual) │
│ tabs:    │   ┌──────────────────┐     │              │
│ Media    │   │                  │     │ selection-   │
│ Audio    │   │   live preview   │     │ aware:       │
│ Templates│   │                  │     │ text / grade │
│ Text     │   └──────────────────┘     │ / template / │
│          │   ◀ Zoom Control Panel ▶   │ transform    │
├──────────┴───────────────────────────┴──────────────┤
│  SMART TIMELINE  (adaptive, multi-track)             │
└──────────────────────────────────────────────────────┘
```

- **Left — Asset Library**: tabbed `Media · Audio · Templates · Text`. Thumbnails generated via `ffprobe`+frame grab (extends [`video.py`](video.py)). Items are drag sources.
- **Center — Preview Canvas**: aspect ratio driven by `project.format` (the four presets already in [`app.py`](app.py)). Renders the compositor output at the playhead. Hosts on-canvas handles (move/scale/rotate) and the zoom panel.
- **Right — Property Panel**: pure function of the current selection. Selecting text → typography/animation; a clip → transform + effects + grade; a template slot → swap media + customize. Empty selection → project/export settings.

The right panel is also a **drag source for text**: text-style chips drag onto the canvas to create a positioned text clip (writes a `text` track clip at the drop point).

---

## 4. Smart Timeline

A single timeline component that **re-parameterizes itself from project duration**, rather than two separate modes:

| Project length | Zoom default | Track density | Behavior |
|---|---|---|---|
| ≤ 30s (Short/Trend) | ~40 px/s | tall tracks, big thumbs | beat markers prominent, snap-to-beat on |
| 30s–5m (Ad/Reel) | adaptive fit | medium | grouped thumbnails |
| 5m–45m+ (Podcast) | ~2 px/s + minimap | compact lanes, waveform-first | virtualized rendering, chapter markers |

Implementation notes:
- **Virtualized rendering** (only draw clips intersecting the viewport) is mandatory for 45m+ — never mount thousands of DOM nodes.
- **Beat markers** come straight from `BeatGrid.beats` ([audio.py](audio.py:20)); cut points use the existing `cut_points(beats_per_cut)` logic.
- **Snapping** to: beats, playhead, clip edges, markers. Magnetic timeline keeps the main track gapless.
- A persistent **minimap/overview strip** for long-form navigation.

---

## 5. Drag-and-Drop ecosystem

Three drop interactions, one unified controller:

1. **Media → template slot**: dragging a file onto a placeholder zone *replaces the placeholder media* while preserving the slot's framing, duration, and animations. (Slot defines `in/out` + `transform`; only `media` id swaps.)
2. **Media → timeline**: standard insert/overwrite with beat-snap.
3. **Text chip → canvas**: creates a text clip at drop coordinates with the chip's preset animation.

Drag payloads are typed (`media`, `text-style`, `template`, `effect`); valid drop zones highlight on `dragenter`. An effect chip can also be dropped directly **onto a clip** to apply it.

---

## 6. Precision Zoom & Effect Panel

A floating/dockable panel anchored to the preview, for *frame-space precision* — distinct from timeline zoom.

- **Quick buttons**: `Fit to Screen` · `100%` · `Custom Crop`, plus a zoom slider (10%–800%) and a numeric field.
- **Pan** via space-drag or scroll; a small navigator inset shows the visible region within the full frame.
- **Why it matters for effects**: when you zoom into a region of the *frame*, effect tools (blur brush, color-correction mask, overlay placement, keyframe handles) operate in that magnified space, so a mask edge or blur boundary lands exactly where intended. Zoom state is view-only and never bakes into the export.
- **Custom Crop** writes to the clip's `transform` (`scale`,`x`,`y`) and can be keyframed → drives Ken Burns / punch-in, and is the same field auto-reframe targets.

```
┌─ Zoom & Effect ───────────────┐
│ [Fit] [100%] [Custom Crop]    │
│ ──────●────────  142%         │
│ ┌───────┐  effect-aware:      │
│ │ ▓▓    │  brush / mask edit  │
│ │  navig│  in magnified space │
│ └───────┘                     │
└───────────────────────────────┘
```

---

## 7. Dynamic Template Engine

A template is the Project Document with **slots** instead of bound media, plus locked styling.

```jsonc
{
  "id": "trend.punchy-captions.v2",
  "category": "Trend",            // Podcast | Short | Trend | Ad
  "format": "9:16",
  "mood": "high-contrast",        // ← drives default grade (§8)
  "slots": [
    { "id": "hook",  "in": 0.0, "out": 1.5, "transform": {...}, "label": "Hook clip" },
    { "id": "body",  "in": 1.5, "out": 6.0, "transform": {...} }
  ],
  "text": [ { "preset": "viral-pop", "anim": "word-by-word", "at": 0.2 } ],
  "transitions": ["zoomin", "smoothleft"],   // reuse assemble.TRANSITIONS
  "beatSync": true
}
```

- Templates ship pre-set transitions (the 56 already in [`assemble.py`](assemble.py:23)), text animations, and placeholder slots.
- Applying a template instantiates tracks; user fills slots via drag-drop (§5).
- Categories map directly to the brief: **Podcast · Short · Trend · Ad**.

---

## 8. Context-Aware Color Grading

Extends the existing `GRADES` dict ([assemble.py](assemble.py:47)) into a mood-driven suite:

- **One-Tone presets** select a grade automatically from the template's `mood`:
  | Template mood | Auto grade (existing key) |
  |---|---|
  | Home-decor / "Warm Cozy" | `warm (golden hour)` |
  | Sales / "High Contrast" | `vibrant pop` |
  | Podcast / "Cinematic Teal" | `cinematic (teal-orange)` |
  | Moody | `cool (moody blue)` |
- Manual suite in the right panel: exposure/contrast/saturation/temperature sliders and LUT import, all compiling to ffmpeg `eq`/`colorbalance`/`colortemperature` chains (same primitives already used).
- New work: live preview LUTs on GPU; the export path already supports grade injection (`assemble` `grade=` arg).

---

## 9. Podcast & Long-Form tools

| Feature | Implementation |
|---|---|
| **AI silence removal** | Detect non-speech gaps (librosa RMS / webrtcvad), propose ripple-deletes the user can review on the timeline |
| **Auto-captioning + speaker detection** | `whisper` for transcription → `pyannote.audio` diarization → caption track with per-speaker styling; editable transcript-linked text |
| **Multi-cam sync** | Align angles by audio cross-correlation; switch active angle on the timeline; one master audio bed |
| **Chapters/markers** | Long-form navigation on the minimap |

These run as engine-side workers; results return as editable timeline data, never destructive.

---

## 10. Trend & Short-Form tools

| Feature | Implementation |
|---|---|
| **Auto-reframe (16:9 → 9:16)** | Subject detection (face/saliency) drives keyframed `transform` — the *same* crop field the zoom panel and Custom Crop write |
| **Beat-sync markers** | Direct reuse of `BeatGrid` ([audio.py](audio.py)); snap cuts/text hits to beats, `beats_per_cut` already implemented |
| **Viral text animations** | Preset library: word-by-word, bounce, typewriter, karaoke-highlight (driven by caption timing) |

---

## 11. Phased roadmap

1. **Engine service** — wrap existing Python core behind a local API (project → ffmpeg graph). *Zero UI risk; reuses [assemble.py](assemble.py) as-is.*
2. **Shell + three panels + canvas** — Tauri/React skeleton, media ingest, static preview.
3. **Smart timeline** — multi-track, virtualized, beat markers from `audio.py`.
4. **Drag-drop + Zoom/Effect panel + transform keyframes.**
5. **Template engine + context-aware grading.**
6. **AI workers** — captions, silence removal, auto-reframe, multi-cam.

Each phase is shippable; the export path is real from day one because the engine already produces finished MP4s.

---

## 12. Open decisions

- **Stack**: Tauri+Python (recommended) vs Electron-only vs fully-native (Qt/Skia).
- **Preview compositor**: `wgpu` vs embedded `mpv`/libplacebo vs WebGL.
- **Caption model**: local whisper (private, slower) vs hosted API (faster, network).
- **Template distribution**: bundled pack vs downloadable/cloud library.
