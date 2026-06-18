"""Traditional 'timeline' renderer.

Unlike the beat-sync engine in [assemble.py](assemble.py) — which loops silent
clips and cuts them onto a separate music track — this places clips in sequence
and **keeps each clip's own audio**. It supports per-clip trims (in/out) and an
'as-is' fast path that stream-copies a single untouched clip.

Used when a project's `mode == "timeline"`. Clips without audio get matched
silence so the concat stays aligned. Hard cuts only in this first cut (no
crossfades / music bed yet).
"""
from __future__ import annotations

import os
import subprocess

from .assemble import GRADES
from .project import Project
from .tools import ensure_tools
from .video import probe


class TimelineError(ValueError):
    pass


def _resolve_clips(project: Project) -> list[dict]:
    """Return [{path, start, dur, w, h, has_audio}] for the video track."""
    video = project.first_track("video")
    if video is None or not video.clips:
        raise TimelineError("Timeline has no video clips.")

    out = []
    for clip in video.clips:
        item = project.media_by_id(clip.media)
        if item is None:
            raise TimelineError(f"Clip references unknown media id: {clip.media!r}")
        if not os.path.isfile(item.path):
            raise FileNotFoundError(f"Clip not found:\n{item.path}")
        info = probe(item.path)
        if info.width == 0:
            raise TimelineError(f"This file has no video track:\n{item.path}")

        start = max(0.0, clip.start)
        full_end = clip.end if clip.end is not None else info.duration
        dur = max(0.05, full_end - start)
        out.append({
            "path": item.path, "start": start, "dur": dur, "zoom": clip.zoom,
            "mute": clip.mute,
            "w": info.width, "h": info.height, "has_audio": info.has_audio,
        })
    return out


def _resolve_audio(project: Project) -> list[dict]:
    """Detached/extra audio segments on the timeline's audio track."""
    track = project.first_track("audio")
    if track is None or not track.clips:
        return []
    segs = []
    for clip in track.clips:
        item = project.media_by_id(clip.media)
        if item is None or not os.path.isfile(item.path):
            continue
        info = probe(item.path)
        start = max(0.0, clip.start)
        full_end = clip.end if clip.end is not None else info.duration
        segs.append({"path": item.path, "start": start,
                     "dur": max(0.05, full_end - start),
                     "offset": max(0.0, clip.offset)})
    return segs


def _is_as_is(project: Project, clips: list[dict]) -> bool:
    """A single untouched clip in Original format with no grade -> copy."""
    s = project.settings
    return (len(clips) == 1
            and project.format.is_original
            and s.grade in ("", "none")
            and clips[0]["start"] == 0.0
            and clips[0]["zoom"] <= 1.001
            and not clips[0]["mute"]
            and not _resolve_audio(project)
            and project.first_track("video").clips[0].end is None)


def _render_audio_only(segs: list[dict], output_path: str, progress=None) -> str:
    """Export just the audio track (no video clips) — 'save the audio'."""
    inputs, filters, labels = [], [], []
    for k, s in enumerate(segs):
        inputs += ["-ss", f"{s['start']:.4f}", "-t", f"{s['dur']:.4f}", "-i", s["path"]]
        d = int(s["offset"] * 1000)
        filters.append(
            f"[{k}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS,adelay={d}|{d}[da{k}]"
        )
        labels.append(f"[da{k}]")
    fc = ";".join(filters)
    if len(labels) == 1:
        amap = labels[0]
    else:
        fc += (";" + "".join(labels) +
               f"amix=inputs={len(labels)}:normalize=0:duration=longest[outa]")
        amap = "[outa]"
    if progress:
        progress("exporting audio…")
    _run(["ffmpeg", "-y"] + inputs +
         ["-filter_complex", fc, "-map", amap, "-c:a", "aac", "-b:a", "192k",
          "-vn", output_path])
    if progress:
        progress("done")
    return output_path


def render_timeline(project: Project, output_path: str, progress=None) -> str:
    ensure_tools()
    video = project.first_track("video")
    if video is None or not video.clips:
        # no video — export the audio track on its own, if any
        segs = _resolve_audio(project)
        if segs:
            return _render_audio_only(segs, output_path, progress)
        raise TimelineError("Timeline is empty.")
    clips = _resolve_clips(project)

    # --- as-is fast path: leave the clip exactly as it is ---
    if _is_as_is(project, clips):
        if progress:
            progress("copying source (as-is)…")
        cmd = ["ffmpeg", "-y", "-i", clips[0]["path"],
               "-c", "copy", output_path]
        _run(cmd)
        if progress:
            progress("done")
        return output_path

    fps = project.format.fps or 30
    if project.format.is_original:
        w, h = clips[0]["w"], clips[0]["h"]   # match the first clip
    else:
        w, h = project.format.w, project.format.h

    inputs: list[str] = []
    filters: list[str] = []
    concat_labels: list[str] = []
    silent_input_idx = len(clips)   # lavfi silence inputs come after the clips

    for i, c in enumerate(clips):
        inputs += ["-ss", f"{c['start']:.4f}", "-t", f"{c['dur']:.4f}",
                   "-i", c["path"]]
        vf = (f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
              f"crop={w}:{h},setsar=1")
        z = c.get("zoom", 1.0)
        if z and z > 1.001:
            # center punch-in: crop a smaller region, then scale back to full
            cw = max(2, int(w / z) // 2 * 2)
            ch = max(2, int(h / z) // 2 * 2)
            vf += f",crop={cw}:{ch}:({w}-{cw})/2:({h}-{ch})/2,scale={w}:{h}"
        vf += f",fps={fps},format=yuv420p,settb=AVTB[v{i}]"
        filters.append(vf)

    next_idx = silent_input_idx   # running index for appended (lavfi/audio) inputs
    for i, c in enumerate(clips):
        if c["has_audio"] and not c["mute"]:
            filters.append(
                f"[{i}:a]aresample=44100,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[a{i}]"
            )
        else:   # no audio, or muted (audio detached) -> matched silence
            inputs += ["-f", "lavfi", "-t", f"{c['dur']:.4f}",
                       "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
            filters.append(f"[{next_idx}:a]asetpts=PTS-STARTPTS[a{i}]")
            next_idx += 1
        concat_labels.append(f"[v{i}][a{i}]")

    n = len(clips)
    chain = "".join(concat_labels) + f"concat=n={n}:v=1:a=1[cv][va]"

    grade_filter = GRADES.get(project.settings.grade, "")
    if grade_filter:
        chain += f";[cv]{grade_filter}[outv]"
        vlabel = "outv"
    else:
        vlabel = "cv"

    # detached / extra audio track: place each segment at its timeline offset
    # and mix it over the video-track audio
    seg_labels = []
    for k, sgmt in enumerate(_resolve_audio(project)):
        inputs += ["-ss", f"{sgmt['start']:.4f}", "-t", f"{sgmt['dur']:.4f}",
                   "-i", sgmt["path"]]
        d = int(sgmt["offset"] * 1000)
        filters.append(
            f"[{next_idx}:a]aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS,adelay={d}|{d}[da{k}]"
        )
        seg_labels.append(f"[da{k}]")
        next_idx += 1

    if seg_labels:
        chain += (f";[va]{''.join(seg_labels)}amix="
                  f"inputs={1 + len(seg_labels)}:normalize=0:duration=first[outa]")
        alabel = "outa"
    else:
        alabel = "va"

    filter_complex = ";".join(filters) + ";" + chain

    cmd = ["ffmpeg", "-y"] + inputs + [
        "-filter_complex", filter_complex,
        "-map", f"[{vlabel}]", "-map", f"[{alabel}]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "192k",
        output_path,
    ]
    if progress:
        progress(f"timeline · {n} clip(s), encoding…")
    _run(cmd)
    if progress:
        progress("done")
    return output_path


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:])
