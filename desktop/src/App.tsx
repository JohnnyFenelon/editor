import { useEffect, useMemo, useRef, useState } from "react";
import { open, save } from "@tauri-apps/plugin-dialog";
import { convertFileSrc } from "@tauri-apps/api/core";
import { engine, type Health, type Job } from "./engine";

// --- library + timeline model (mirrors ../../project.py) --------------------
type Kind = "video" | "audio";
type Lib = { id: string; path: string; kind: Kind;
             duration: number; hasAudio: boolean; w: number; h: number };
type Clip = { id: string; mediaId: string; start: number; end: number | null;
              zoom: number; mute: boolean };
type AudioSeg = { id: string; fromClip: string; mediaId: string;
                  start: number; end: number | null; offset: number; dur: number };
type Tab = "media" | "audio" | "templates" | "text";

const FORMATS = {
  "Original (match source)": { w: 0, h: 0, fps: 30 },
  "9:16 Shorts": { w: 1080, h: 1920, fps: 30 },
  "1:1 Square": { w: 1080, h: 1080, fps: 30 },
  "16:9 Podcast": { w: 1920, h: 1080, fps: 30 },
  "4:5 Feed": { w: 1080, h: 1350, fps: 30 },
} as const;

const PACE = { "Every beat": 1, "Every 2 beats": 2, "Every 4 beats": 4 };

// Approximate the export grades in the preview via CSS filters (the real LUT
// chain is applied by ffmpeg on export).
const GRADE_CSS: Record<string, string> = {
  "none": "none",
  "cinematic (teal-orange)": "contrast(1.12) saturate(1.15)",
  "warm (golden hour)": "sepia(0.25) saturate(1.1) brightness(1.03)",
  "cool (moody blue)": "saturate(0.95) brightness(0.98) hue-rotate(-12deg)",
  "vintage film": "sepia(0.3) saturate(0.85) contrast(0.95)",
  "noir (b&w)": "grayscale(1) contrast(1.2)",
  "vibrant pop": "saturate(1.4) contrast(1.1)",
};

const baseName = (p: string) => p.split(/[\\/]/).pop() ?? p;
const uid = () => Math.random().toString(36).slice(2, 9);

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [library, setLibrary] = useState<Lib[]>([]);
  const [clips, setClips] = useState<Clip[]>([]);
  const [mode, setMode] = useState<"beatsync" | "timeline">("beatsync");
  const [tab, setTab] = useState<Tab>("media");
  const [formatKey, setFormatKey] = useState<keyof typeof FORMATS>("9:16 Shorts");
  const [grade, setGrade] = useState("none");
  const [transition, setTransition] = useState("random");
  const [pace, setPace] = useState<keyof typeof PACE>("Every beat");
  const [playhead, setPlayhead] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [activeIdx, setActiveIdx] = useState(0);
  const [videoErr, setVideoErr] = useState(false);
  const [proxies, setProxies] = useState<Record<string, string>>({});
  const [proxyBusy, setProxyBusy] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [soloAudio, setSoloAudio] = useState(false);
  const [audioSegs, setAudioSegs] = useState<AudioSeg[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const drag = useRef<{ media?: string; clip?: string }>({});
  const videoRef = useRef<HTMLVideoElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const seekRef = useRef(0);
  const tlRef = useRef<HTMLDivElement>(null);
  const [tlWidth, setTlWidth] = useState(900);   // timeline viewport width (px)
  const [tlZoom, setTlZoom] = useState(1);        // 1 = fit; >1 = scrollable

  useEffect(() => { engine.health().then(setHealth).catch(() => setHealth(null)); }, []);

  // track the timeline viewport width so "fit" zoom is accurate
  useEffect(() => {
    const el = tlRef.current; if (!el) return;
    const ro = new ResizeObserver(() => setTlWidth(el.clientWidth));
    ro.observe(el); setTlWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const format = FORMATS[formatKey];
  const libById = (id: string) => library.find((l) => l.id === id);
  const clipDur = (c: Clip) =>
    Math.max(0.05, (c.end ?? libById(c.mediaId)?.duration ?? 0) - c.start);
  const outOf = (c: Clip) => c.end ?? libById(c.mediaId)?.duration ?? 0;
  const videoTotal = clips.reduce((s, c) => s + clipDur(c), 0);
  const audioEnd = audioSegs.reduce((m, s) => Math.max(m, s.offset + s.dur), 0);
  const total = Math.max(videoTotal, audioEnd) || 1;
  const pxPerSec = (tlWidth / total) * tlZoom;   // fit at zoom 1, wider beyond
  const laneWidth = total * pxPerSec;
  const audioLib = library.filter((l) => l.kind === "audio");
  const videoLib = library.filter((l) => l.kind === "video");

  const offsets = useMemo(() => {
    const o: number[] = []; let acc = 0;
    for (const c of clips) { o.push(acc); acc += clipDur(c); }
    return o;
  }, [clips, library]);

  function locate(t: number) {
    for (let i = 0; i < clips.length; i++) {
      const d = clipDur(clips[i]);
      if (t < offsets[i] + d || i === clips.length - 1)
        return { i, localT: clips[i].start + Math.max(0, t - offsets[i]) };
    }
    return { i: 0, localT: 0 };
  }

  const idx = Math.min(activeIdx, Math.max(0, clips.length - 1));
  const activeClip = clips[idx] ?? null;
  const activeLib = activeClip ? libById(activeClip.mediaId) : null;
  // play the H.264 proxy if one was built for this clip, else the original
  const srcPath = (activeClip && proxies[activeClip.mediaId]) || activeLib?.path || "";
  const videoSrc = srcPath ? convertFileSrc(srcPath) : "";
  const localT = activeClip ? activeClip.start + Math.max(0, playhead - offsets[idx]) : 0;
  // fallback still-frame for codecs the WebView can't decode (e.g. HEVC)
  const frameSrc = activeLib ? engine.previewUrl(activeLib.path, localT, 540) : "";

  // timeline audio track (added music / detached audio) playing under the playhead
  const activeSeg = useMemo(() =>
    audioSegs.find((s) => playhead >= s.offset - 0.001 && playhead < s.offset + s.dur),
    [audioSegs, playhead]);
  const audioPath = activeSeg
    ? (proxies[activeSeg.mediaId] ?? libById(activeSeg.mediaId)?.path ?? "") : "";
  const audioSrc = audioPath ? convertFileSrc(audioPath) : "";

  useEffect(() => { if (activeIdx > clips.length - 1) setActiveIdx(0); }, [clips.length]);
  useEffect(() => { setVideoErr(false); }, [videoSrc]);

  // single source of truth for play/pause (play() rejections are benign)
  useEffect(() => {
    const v = videoRef.current; if (!v) return;
    if (playing) v.play().catch(() => {});
    else v.pause();
  }, [playing, idx, videoSrc]);

  // mute the clip's own audio when removed/detached, or when soloing the audio track
  useEffect(() => {
    if (videoRef.current) videoRef.current.muted = !!activeClip?.mute || soloAudio;
  }, [activeClip?.mute, soloAudio, videoSrc]);

  // drive the separate timeline-audio element (added music / detached audio)
  useEffect(() => {
    const a = audioRef.current; if (!a) return;
    if (playing && activeSeg) {
      const want = activeSeg.start + Math.max(0, playhead - activeSeg.offset);
      if (Math.abs(a.currentTime - want) > 0.3) a.currentTime = want;
      a.play().catch(() => {});
    } else { a.pause(); }
  }, [playing, activeSeg?.id, audioSrc]);

  const isOriginal = format.w <= 0 || format.h <= 0;
  const portrait = isOriginal ? (activeLib ? activeLib.h >= activeLib.w : true)
                              : format.h >= format.w;
  function fmtAspect() {
    if (!isOriginal) return `${format.w} / ${format.h}`;
    return activeLib && activeLib.w ? `${activeLib.w} / ${activeLib.h}` : "9 / 16";
  }

  // --- transport -----------------------------------------------------------
  function seekTo(t: number) {
    const { i, localT } = locate(t);
    setPlayhead(t); seekRef.current = localT;
    if (i !== idx) setActiveIdx(i);
    else if (videoRef.current) videoRef.current.currentTime = localT;
  }
  const audioOnly = clips.length === 0 && audioSegs.length > 0;
  function togglePlay() {
    if ((!clips.length && !audioSegs.length) || (clips.length > 0 && videoErr)) return;
    if (!playing && playhead >= total - 0.05) { setPlayhead(0); seekRef.current = 0; }
    setPlaying((p) => !p);
  }
  function onScrub(t: number) { if (playing) setPlaying(false); seekTo(t); }
  function onLoaded() {
    const v = videoRef.current; if (!v) return;
    v.currentTime = seekRef.current;
    // resume playback after a clip swap (the effect's play() can be aborted by
    // the source change, leaving the next clip loaded-but-paused = silent)
    if (playing) v.play().catch(() => {});
    // correct an unknown/zero duration from the actually-decoded media
    if (activeLib && isFinite(v.duration) && v.duration > 0 &&
        Math.abs(v.duration - activeLib.duration) > 0.25) {
      const id = activeLib.id;
      setLibrary((cur) => cur.map((l) =>
        (l.id === id ? { ...l, duration: v.duration } : l)));
    }
  }
  function advance() {
    const v = videoRef.current;
    if (idx >= clips.length - 1) { v?.pause(); setPlaying(false); setPlayhead(total); return; }
    seekRef.current = clips[idx + 1].start; setActiveIdx(idx + 1);
  }
  function onTime() {
    const v = videoRef.current; if (!v || !activeClip || !playing) return;
    if (v.currentTime >= outOf(activeClip) - 0.04) { advance(); return; }
    const np = offsets[idx] + (v.currentTime - activeClip.start);
    setPlayhead(np);
    const a = audioRef.current;   // keep the audio track aligned to the video clock
    if (a && activeSeg) {
      const want = activeSeg.start + (np - activeSeg.offset);
      if (want >= 0 && Math.abs(a.currentTime - want) > 0.35) a.currentTime = want;
    }
  }
  // when audio is the only track, the <audio> element is the playback clock
  function onAudioTime() {
    if (clips.length > 0) return;   // video drives the clock when present
    const a = audioRef.current; if (!a || !playing || !activeSeg) return;
    const np = activeSeg.offset + (a.currentTime - activeSeg.start);
    if (np >= total - 0.05) { a.pause(); setPlaying(false); setPlayhead(total); return; }
    setPlayhead(np);
  }
  function onAudioLoaded() {
    const a = audioRef.current; if (!a) return;
    if (clips.length === 0 && activeSeg)   // seek audio-only clock to playhead
      a.currentTime = activeSeg.start + Math.max(0, playhead - activeSeg.offset);
    if (!activeSeg || !isFinite(a.duration) || a.duration <= 0) return;
    const { id: segId, mediaId } = activeSeg, d = a.duration;
    setLibrary((cur) => cur.map((l) =>
      (l.id === mediaId && Math.abs(l.duration - d) > 0.25 ? { ...l, duration: d } : l)));
    setAudioSegs((cur) => cur.map((s) =>
      (s.id === segId && s.end == null && Math.abs(s.dur - d) > 0.25 ? { ...s, dur: d } : s)));
  }
  // razor: split the video clip AND any audio segment under the playhead
  function splitAtPlayhead() {
    const T = playhead;
    setClips((cur) => {
      const out: Clip[] = []; let acc = 0;
      for (const c of cur) {
        const d = clipDur(c);
        if (T > acc + 0.1 && T < acc + d - 0.1) {
          const at = c.start + (T - acc);
          out.push({ ...c, id: uid(), end: at });
          out.push({ ...c, id: uid(), start: at });
        } else out.push(c);
        acc += d;
      }
      return out;
    });
    setAudioSegs((cur) => {
      const out: AudioSeg[] = [];
      for (const s of cur) {
        if (T > s.offset + 0.1 && T < s.offset + s.dur - 0.1) {
          const cut = T - s.offset, at = s.start + cut;
          out.push({ ...s, id: uid(), end: at, dur: cut });
          out.push({ ...s, id: uid(), start: at, offset: s.offset + cut, dur: s.dur - cut });
        } else out.push(s);
      }
      return out;
    });
  }
  function setClipZoom(z: number) {
    const id = clips[idx]?.id; if (!id) return;
    setClips((cur) => cur.map((c) => (c.id === id ? { ...c, zoom: z } : c)));
  }
  // codec the WebView can't decode -> build an H.264 proxy and swap to it
  async function onVideoError() {
    const lib = activeLib, clip = activeClip;
    setPlaying(false); setVideoErr(true);   // show frames meanwhile
    if (!lib || !clip || proxies[clip.mediaId] || proxyBusy) return;
    setProxyBusy(true);
    try {
      const { proxy } = await engine.proxy(lib.path);
      setProxies((p) => ({ ...p, [clip.mediaId]: proxy }));  // src change clears videoErr
    } catch { /* stay on frame fallback */ }
    finally { setProxyBusy(false); }
  }
  const frameStyle = { transform: `scale(${activeClip?.zoom ?? 1})`,
                       filter: GRADE_CSS[grade] ?? "none" };

  async function addMedia(kind: Kind) {
    const exts = kind === "video"
      ? ["mp4", "mov", "m4v", "mkv", "webm", "avi", "mpg", "mpeg", "ts", "3gp"]
      : ["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus", "wma", "aiff"];
    const picked = await open({
      multiple: kind === "video",
      filters: [{ name: kind === "video" ? "Video" : "Audio", extensions: exts },
                { name: "All files", extensions: ["*"] }],
    });
    if (!picked) return;
    const paths = Array.isArray(picked) ? picked : [picked];
    for (const path of paths) {
      let info = { duration: 0, has_audio: false, width: 0, height: 0 };
      try { info = await engine.probe(path); } catch { /* offline: keep zeros */ }
      const id = uid();
      setLibrary((cur) => [...cur, { id, path, kind, duration: info.duration,
        hasAudio: info.has_audio, w: info.width, h: info.height }]);
      if (kind === "video") {
        setClips((cur) => [...cur, { id: uid(), mediaId: id, start: 0, end: null, zoom: 1, mute: false }]);
        if (info.has_audio) setMode("timeline");
      } else {
        setTab("audio");
        if (mode === "timeline") {   // put it straight on the timeline audio lane
          const dur = info.duration > 0 ? info.duration : 30;
          setAudioSegs((cur) => {
            const end = cur.reduce((m, s) => Math.max(m, s.offset + s.dur), 0);
            return [...cur, { id: uid(), fromClip: "", mediaId: id,
              start: 0, end: null, offset: end, dur }];
          });
        }
      }
    }
  }
  function addAudioSegFromLib(libId: string) {
    const lib = libById(libId); if (!lib || lib.kind !== "audio") return;
    const dur = lib.duration > 0 ? lib.duration : 30;
    setAudioSegs((cur) => {   // append after existing audio so it doesn't overlap
      const end = cur.reduce((m, s) => Math.max(m, s.offset + s.dur), 0);
      return [...cur, { id: uid(), fromClip: "", mediaId: lib.id,
        start: 0, end: null, offset: end, dur }];
    });
  }
  function dropAudioOnLane() {
    const m = drag.current.media; drag.current = {};
    if (m) addAudioSegFromLib(m);
  }
  // click a library item to add it: video -> new clip, audio -> onto the lane
  function addFromLibrary(libId: string) {
    const lib = libById(libId); if (!lib) return;
    if (lib.kind === "video")
      setClips((cur) => [...cur, { id: uid(), mediaId: libId, start: 0, end: null, zoom: 1, mute: false }]);
    else { setMode("timeline"); addAudioSegFromLib(libId); }
  }

  // --- drag and drop -------------------------------------------------------
  function dropOnTrack() {
    const m = drag.current.media; drag.current = {};
    if (m && libById(m)?.kind === "video")
      setClips((cur) => [...cur, { id: uid(), mediaId: m, start: 0, end: null, zoom: 1, mute: false }]);
  }
  function reorder(targetClipId: string) {
    const from = drag.current.clip; drag.current = {};
    if (!from || from === targetClipId) return;
    setClips((cur) => {
      const arr = [...cur];
      const fi = arr.findIndex((c) => c.id === from);
      const ti = arr.findIndex((c) => c.id === targetClipId);
      if (fi < 0 || ti < 0) return cur;
      const [moved] = arr.splice(fi, 1); arr.splice(ti, 0, moved);
      return arr;
    });
  }
  const removeClip = (id: string) => {
    setClips((cur) => cur.filter((c) => c.id !== id));
    setAudioSegs((cur) => cur.filter((s) => s.fromClip !== id));
  };
  function updateSel(patch: Partial<Clip>) {
    if (!selected) return;
    setClips((cur) => cur.map((c) => (c.id === selected ? { ...c, ...patch } : c)));
  }
  // detach a clip's audio onto its own lane (clip goes silent, audio mixes on export)
  function detachAudio(clipId: string) {
    const i = clips.findIndex((c) => c.id === clipId);
    const c = clips[i]; if (!c) return;
    setClips((cur) => cur.map((x) => (x.id === clipId ? { ...x, mute: true } : x)));
    setAudioSegs((cur) => [...cur, { id: uid(), fromClip: clipId, mediaId: c.mediaId,
      start: c.start, end: c.end, offset: offsets[i], dur: clipDur(c) }]);
  }
  function reattachAudio(clipId: string) {
    setClips((cur) => cur.map((x) => (x.id === clipId ? { ...x, mute: false } : x)));
    setAudioSegs((cur) => cur.filter((s) => s.fromClip !== clipId));
  }
  // remove the video clip but keep its audio on the lane (to save/split/play alone)
  function removeVideoKeepAudio(clipId: string) {
    const i = clips.findIndex((c) => c.id === clipId);
    const c = clips[i]; if (!c) return;
    setAudioSegs((cur) => cur.some((s) => s.fromClip === clipId) ? cur
      : [...cur, { id: uid(), fromClip: clipId, mediaId: c.mediaId,
          start: c.start, end: c.end, offset: offsets[i], dur: clipDur(c) }]);
    setClips((cur) => cur.filter((x) => x.id !== clipId));
    setSelected(null);
  }

  // --- build project + export ---------------------------------------------
  function buildProject() {
    const ids = new Set<string>([...clips.map((c) => c.mediaId),
                                 ...audioSegs.map((s) => s.mediaId)]);
    const media = [...ids].map((id) => {
      const l = libById(id)!;
      return { id, path: l.path, kind: l.kind };
    });
    const tracks: any[] = [{ kind: "video",
      clips: clips.map((c) => ({ media: c.mediaId, start: c.start,
                                 end: c.end, zoom: c.zoom, mute: c.mute })) }];
    if (mode === "timeline" && audioSegs.length) {
      tracks.push({ kind: "audio", clips: audioSegs.map((s) =>
        ({ media: s.mediaId, start: s.start, end: s.end, offset: s.offset })) });
    }
    if (mode === "beatsync" && audioLib[0]) {
      if (!media.find((m) => m.id === audioLib[0].id))
        media.push({ id: audioLib[0].id, path: audioLib[0].path, kind: "audio" });
      tracks.push({ kind: "audio", clips: [{ media: audioLib[0].id }] });
    }
    return { mode, format, media, tracks,
      settings: { beats_per_cut: PACE[pace], transition, grade } };
  }
  async function doExport() {
    const output = await save({ defaultPath: "beatcut_output.mp4",
      filters: [{ name: "MP4", extensions: ["mp4"] }] });
    if (!output) return;
    try {
      const { job: id } = await engine.export(buildProject(), output);
      setJob(await engine.waitForJob(id, setJob));
    } catch (e) {
      setJob({ id: "", state: "error", progress: "", output: null, error: String(e) });
    }
  }

  const canExport = job?.state !== "running" &&
    ((clips.length > 0 && (mode === "timeline" || audioLib.length > 0)) ||
     (mode === "timeline" && audioSegs.length > 0));
  const sel = clips.find((c) => c.id === selected) ?? null;
  const shown = tab === "audio" ? audioLib : tab === "media" ? videoLib : [];

  return (
    <div className="app">
      <header className="topbar">
        <span className="logo">◆ BeatCut Studio</span>
        <div className="modesw">
          <button className={mode === "beatsync" ? "on" : ""}
            onClick={() => setMode("beatsync")}>Beat-sync</button>
          <button className={mode === "timeline" ? "on" : ""}
            onClick={() => setMode("timeline")}>Timeline</button>
        </div>
        <span className={`status ${health?.ffmpeg ? "ok" : "bad"}`}>
          {health ? (health.ffmpeg ? `engine ${health.version}` : "ffmpeg missing")
                  : "engine offline"}
        </span>
        <button className="primary" disabled={!canExport} onClick={doExport}>
          {job?.state === "running" ? "Rendering…" : "Export"}
        </button>
      </header>

      <div className="cols">
        {/* LEFT — library with working tabs */}
        <aside className="left">
          <div className="tabs">
            {(["media", "audio", "templates", "text"] as Tab[]).map((t) => (
              <button key={t} className={`tab ${tab === t ? "on" : ""}`}
                onClick={() => setTab(t)}>
                {t[0].toUpperCase() + t.slice(1)}</button>
            ))}
          </div>
          <div className="lib">
            {(tab === "media" || tab === "audio") && shown.map((m) => (
              <div key={m.id} className={`item ${m.kind}`} title={m.path}
                draggable
                onDragStart={() => (drag.current = { media: m.id })}>
                <span>{m.kind === "video" ? "▣" : "♪"}</span>
                <span className="nm">{baseName(m.path)}</span>
                {m.kind === "video" && m.hasAudio && <span className="tag">+aud</span>}
                <button className="additem" title="Add to timeline"
                  onClick={() => addFromLibrary(m.id)}>＋</button>
              </div>
            ))}
            {tab === "media" && !videoLib.length &&
              <p className="hint">No clips yet. Use + Clips below.</p>}
            {tab === "audio" && !audioLib.length &&
              <p className="hint">No audio yet. Use + Audio below.</p>}
            {(tab === "templates" || tab === "text") &&
              <p className="hint">{tab === "templates" ? "Templates" : "Text presets"} —
                coming in the next phase.</p>}
          </div>
          <div className="libbtns">
            <button onClick={() => addMedia("video")}>+ Clips</button>
            <button onClick={() => addMedia("audio")}>+ Audio</button>
          </div>
        </aside>

        {/* CENTER — preview player (with codec fallback) + crop */}
        <main className="center">
          <div className="stage">
            <div className="canvas" style={{ aspectRatio: fmtAspect(),
              maxHeight: portrait ? 360 : 240 }}>
              {!activeLib
                ? <span className="ph dashed">{audioOnly
                    ? "audio only — press ▶ to play the audio track"
                    : "add or drop a clip"}</span>
                : !videoErr
                ? <video ref={videoRef} className="frame" src={videoSrc}
                    style={frameStyle}
                    onLoadedMetadata={onLoaded} onTimeUpdate={onTime} onEnded={advance}
                    onError={onVideoError} playsInline />
                : <img className="frame" src={frameSrc} alt="frame" style={frameStyle} />}
            </div>
          </div>
          {audioSrc && <audio ref={audioRef} src={audioSrc}
            onLoadedMetadata={onAudioLoaded} onTimeUpdate={onAudioTime} />}
          {proxyBusy && <p className="codecnote">Preparing a playable preview…</p>}
          {videoErr && !proxyBusy && <p className="codecnote">Showing frames (codec needs a proxy).
            Scrub to preview; export works normally.</p>}
          <div className="transport">
            <button className="play" onClick={togglePlay}
              disabled={(!clips.length && !audioSegs.length) ||
                        (clips.length > 0 && (videoErr || proxyBusy))}
              aria-label={playing ? "Pause" : "Play"}>{playing ? "⏸" : "▶"}</button>
            <input type="range" min={0} max={total} step={0.05} value={playhead}
              onChange={(e) => onScrub(+e.target.value)} />
            <span className="time">{playhead.toFixed(1)}s / {total.toFixed(1)}s</span>
            <button className="split" onClick={splitAtPlayhead}
              disabled={!clips.length && !audioSegs.length}
              title="Split video + audio at the playhead">✂ Split</button>
            <button className={`split ${soloAudio ? "on" : ""}`}
              onClick={() => setSoloAudio((s) => !s)}
              title="Play only the audio track (mute the video)">🔈 Audio only</button>
          </div>
          <div className="zoompanel">
            <span className="zlabel">⌗ Crop</span>
            <button onClick={() => setClipZoom(1)} disabled={!activeClip}>Fit</button>
            <input type="range" min={100} max={400} step={1} disabled={!activeClip}
              value={Math.round((activeClip?.zoom ?? 1) * 100)}
              onChange={(e) => setClipZoom(+e.target.value / 100)} />
            <span className="zval">{Math.round((activeClip?.zoom ?? 1) * 100)}%</span>
          </div>
        </main>

        {/* RIGHT — clip section (when selected) + always-visible settings */}
        <aside className="right">
          {sel && (
            <div className="section">
              <div className="sechead">
                <span className="nm">Clip · {baseName(libById(sel.mediaId)?.path ?? "")}</span>
                <button className="x" onClick={() => setSelected(null)} aria-label="Close">✕</button>
              </div>
              <label className="fld">In (s)
                <input type="number" min={0} step={0.1} value={sel.start}
                  onChange={(e) => updateSel({ start: Math.max(0, +e.target.value) })} />
              </label>
              <label className="fld">Out (s)
                <input type="number" min={0} step={0.1} placeholder="end"
                  value={sel.end ?? ""}
                  onChange={(e) => updateSel({ end: e.target.value === "" ? null : +e.target.value })} />
              </label>
              <p className="hint">Empty Out = whole clip. Crop is in the panel below the preview.</p>
              <div className="audiobtns">
                {sel.mute
                  ? <button onClick={() => reattachAudio(sel.id)}>🔊 Restore audio</button>
                  : <>
                      <button onClick={() => detachAudio(sel.id)}>♪ Separate audio</button>
                      <button onClick={() => updateSel({ mute: true })}>🔇 Remove audio</button>
                    </>}
              </div>
              <p className="hint">Separate = move this clip's audio to its own lane (keep it,
                edit it). Remove = silence the clip so you can add your own audio.</p>
              <button onClick={() => removeVideoKeepAudio(sel.id)}>🎬✕ Remove video, keep audio</button>
              <button onClick={() => { removeClip(sel.id); setSelected(null); }}>Remove clip (+ its audio)</button>
            </div>
          )}
          <div className="section">
            <h4>Format</h4>
            <select value={formatKey} onChange={(e) => setFormatKey(e.target.value as any)}>
              {Object.keys(FORMATS).map((k) => <option key={k}>{k}</option>)}
            </select>
            <h4>Cut pace {mode === "timeline" && <span className="muted">(beat-sync)</span>}</h4>
            <select value={pace} disabled={mode === "timeline"}
              onChange={(e) => setPace(e.target.value as any)}>
              {Object.keys(PACE).map((k) => <option key={k}>{k}</option>)}
            </select>
            <h4>Transition {mode === "timeline" && <span className="muted">(beat-sync)</span>}</h4>
            <select value={transition} disabled={mode === "timeline"}
              onChange={(e) => setTransition(e.target.value)}>
              <option value="random">random</option>
              {health?.transitions.map((t) => <option key={t}>{t}</option>)}
            </select>
            <h4>Color grade</h4>
            <select value={grade} onChange={(e) => setGrade(e.target.value)}>
              {(health?.grades ?? ["none"]).map((g) => <option key={g}>{g}</option>)}
            </select>
            {mode === "beatsync" && !audioLib.length &&
              <p className="hint">Beat-sync needs a music track (+ Audio).</p>}
          </div>
          {job && (
            <p className={`job ${job.state}`}>
              {job.state === "error" ? `Error: ${job.error}`
                : job.state === "done" ? "✓ Exported" : (job.progress || job.state)}
            </p>
          )}
        </aside>
      </div>

      {/* BOTTOM — timeline (zoomable + horizontally scrollable) */}
      <footer className="timeline">
        <div className="ruler">
          <span>{mode === "timeline" ? "timeline · own audio" : "beat-sync · music-driven"}
            {" · "}{portrait ? "vertical" : "wide"}</span>
          <span className="tlzoom">
            <button onClick={() => setTlZoom((z) => Math.max(1, z / 1.5))}
              disabled={tlZoom <= 1} title="Zoom out">−</button>
            <span className="zval">{Math.round(tlZoom * 100)}%</span>
            <button onClick={() => setTlZoom((z) => Math.min(16, z * 1.5))}
              title="Zoom in to scroll">＋</button>
          </span>
        </div>
        <div className="tlscroll" ref={tlRef}>
          <div className="tllanes" style={{ width: `${laneWidth}px` }}>
            <div className="track vid" onDragOver={(e) => e.preventDefault()} onDrop={dropOnTrack}>
              {clips.map((c, i) => {
                const l = libById(c.mediaId);
                return (
                  <span key={c.id}
                    className={`clip v ${selected === c.id ? "sel" : ""} ${i === idx ? "playing" : ""}`}
                    style={{ width: `${clipDur(c) * pxPerSec}px`, flex: "none" }}
                    draggable
                    onDragStart={() => (drag.current = { clip: c.id })}
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={() => reorder(c.id)}
                    onClick={() => { setSelected(c.id); onScrub(offsets[i]); }}>
                    {baseName(l?.path ?? "")}
                    {c.mute ? <i className="muted" title="audio detached">🔇</i>
                      : l?.hasAudio && mode === "timeline" && <i className="dot" />}
                  </span>
                );
              })}
              {!clips.length && <span className="drophint">drag clips here, or use + Clips</span>}
            </div>
            {mode === "timeline" && (
              <div className="track aud rel"
                onDragOver={(e) => e.preventDefault()} onDrop={dropAudioOnLane}>
                {audioSegs.map((s) => (
                  <span key={s.id} className="clip a abs"
                    style={{ left: `${s.offset * pxPerSec}px`,
                             width: `${Math.max(20, s.dur * pxPerSec)}px` }}
                    title={baseName(libById(s.mediaId)?.path ?? "")}
                    onClick={() => onScrub(s.offset)}>
                    <span className="nm">♪ {baseName(libById(s.mediaId)?.path ?? "")}</span>
                    <button className="segx" onClick={(e) => {
                      e.stopPropagation();
                      setAudioSegs((cur) => cur.filter((x) => x.id !== s.id)); }}
                      aria-label="Remove audio">✕</button>
                  </span>
                ))}
                {!audioSegs.length &&
                  <span className="drophint">drag audio here, or use + Audio</span>}
              </div>
            )}
            {mode === "beatsync" && (
              <div className="track aud">
                {audioLib.slice(0, 1).map((m) =>
                  <span key={m.id} className="clip a">♪ {baseName(m.path)}</span>)}
                {!audioLib.length && <span className="drophint">music track (+ Audio)</span>}
              </div>
            )}
            <div className="playline" style={{ left: `${playhead * pxPerSec}px` }} />
          </div>
        </div>
      </footer>
    </div>
  );
}
