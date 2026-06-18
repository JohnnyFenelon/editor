"""Assemble a beat-synced edit from clips + an audio track.

Pipeline:
  1. beat grid -> cut points -> per-segment durations
  2. assign a source clip to each segment (cycled so neighbours differ)
  3. build one ffmpeg filter_complex that:
       - normalises every segment to a common W x H x fps
       - chains them with xfade transitions landing on each beat
       - applies an optional color grade to the whole edit
       - overlays the music track
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from .audio import detect_beats
from .tools import ensure_tools
from .video import probe

# All xfade transitions shipped by ffmpeg 6.x.
TRANSITIONS = [
    "fade", "fadeblack", "fadewhite", "fadegrays", "dissolve", "distance",
    "wipeleft", "wiperight", "wipeup", "wipedown",
    "wipetl", "wipetr", "wipebl", "wipebr",
    "slideleft", "slideright", "slideup", "slidedown",
    "smoothleft", "smoothright", "smoothup", "smoothdown",
    "coverleft", "coverright", "coverup", "coverdown",
    "revealleft", "revealright", "revealup", "revealdown",
    "circleopen", "circleclose", "circlecrop", "rectcrop",
    "vertopen", "vertclose", "horzopen", "horzclose",
    "diagtl", "diagtr", "diagbl", "diagbr",
    "hlslice", "hrslice", "vuslice", "vdslice",
    "hlwind", "hrwind", "vuwind", "vdwind",
    "radial", "pixelize", "hblur", "squeezeh", "squeezev", "zoomin",
]

# Curated list used when transition == "random".
RANDOM_POOL = [
    "fade", "dissolve", "slideleft", "slideright", "slideup", "slidedown",
    "smoothleft", "smoothright", "wipeleft", "wiperight", "circleopen",
    "radial", "pixelize", "zoomin", "coverleft", "coverright",
]

# Color-grade presets -> ffmpeg filter chains (no spaces, list-arg safe).
GRADES = {
    "none": "",
    "cinematic (teal-orange)":
        "colorbalance=rh=0.07:gh=0.02:bh=-0.06:rs=-0.06:bs=0.08,"
        "eq=contrast=1.12:saturation=1.1:gamma=0.98",
    "warm (golden hour)":
        "colortemperature=temperature=4300,eq=saturation=1.08:contrast=1.05",
    "cool (moody blue)":
        "colortemperature=temperature=8200,"
        "eq=contrast=1.1:saturation=0.96:brightness=-0.02",
    "vintage film":
        "colorbalance=rs=0.05:bs=-0.05:rh=0.05:bh=-0.05,"
        "eq=saturation=0.82:contrast=0.96:brightness=0.02,vignette",
    "noir (b&w)":
        "hue=s=0,eq=contrast=1.25:brightness=0.02",
    "vibrant pop":
        "eq=saturation=1.35:contrast=1.12,vibrance=intensity=0.3",
}


@dataclass
class Segment:
    src: str
    duration: float
    transition: str


def build_plan(clips, audio_path, beats_per_cut=1, transition="random",
               min_segment=0.20):
    if not clips:
        raise ValueError("No source clips provided.")

    grid = detect_beats(audio_path)
    cuts = grid.cut_points(beats_per_cut)

    raw = [cuts[i + 1] - cuts[i] for i in range(len(cuts) - 1)]
    durations = [d for d in raw if d >= min_segment]
    if not durations:
        raise ValueError("Audio too short or no usable beats found.")

    t_dur = min(0.35, min(durations) * 0.6)
    t_dur = max(t_dur, 0.08)

    import random
    segs = []
    for i, d in enumerate(durations):
        tr = random.choice(RANDOM_POOL) if transition == "random" else transition
        segs.append(Segment(src=clips[i % len(clips)], duration=d, transition=tr))
    return segs, t_dur


def assemble(clips, audio_path, output_path, width=1080, height=1920, fps=30,
             beats_per_cut=1, transition="random", grade="none", progress=None):
    ensure_tools()  # clear error instead of a cryptic WinError 2

    if not os.path.isfile(audio_path):
        raise FileNotFoundError(f"Audio track not found:\n{audio_path}")
    for c in clips:
        if not os.path.isfile(c):
            raise FileNotFoundError(f"Clip not found:\n{c}")

    segs, t_dur = build_plan(clips, audio_path, beats_per_cut, transition)
    if progress:
        progress(f"{len(segs)} cuts, {t_dur:.2f}s transitions")

    for c in {s.src for s in segs}:
        info = probe(c)
        if info.width == 0:
            raise ValueError(f"This file has no video track:\n{c}")

    inputs = []
    filters = []
    for i, s in enumerate(segs):
        seg_len = s.duration + t_dur
        inputs += ["-stream_loop", "-1", "-t", f"{seg_len:.4f}", "-i", s.src]
        filters.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p,"
            f"settb=AVTB[v{i}]"
        )

    audio_idx = len(segs)
    inputs += ["-i", audio_path]

    if len(segs) == 1:
        chain = "[v0]copy[vchain]"
    else:
        chain = ""
        prev = "v0"
        offset = segs[0].duration
        for i in range(1, len(segs)):
            out = "vchain" if i == len(segs) - 1 else f"x{i}"
            chain += (
                f"[{prev}][v{i}]xfade=transition={segs[i-1].transition}:"
                f"duration={t_dur:.4f}:offset={offset:.4f}[{out}];"
            )
            offset += segs[i].duration
            prev = out
        chain = chain.rstrip(";")

    grade_filter = GRADES.get(grade, "")
    if grade_filter:
        final_label = "vout"
        chain += f";[vchain]{grade_filter}[{final_label}]"
    else:
        final_label = "vchain"

    filter_complex = ";".join(filters) + ";" + chain

    cmd = (
        ["ffmpeg", "-y"] + inputs + [
            "-filter_complex", filter_complex,
            "-map", f"[{final_label}]",
            "-map", f"{audio_idx}:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", output_path,
        ]
    )

    if progress:
        progress("encoding...")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:])
    if progress:
        progress("done")
    return output_path
