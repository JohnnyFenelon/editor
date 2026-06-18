"""Small ffprobe helpers for inspecting source clips."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass


@dataclass
class ClipInfo:
    path: str
    duration: float
    width: int
    height: int
    has_audio: bool


def probe(path: str) -> ClipInfo:
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", path,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
    except FileNotFoundError as e:  # ffprobe itself not on PATH
        from .tools import ToolsMissingError, INSTALL_HELP
        raise ToolsMissingError(INSTALL_HELP) from e
    except subprocess.CalledProcessError as e:
        raise ValueError(f"Could not read this file:\n{path}\n\n{e.stderr}") from e
    data = json.loads(out)

    width = height = 0
    has_audio = False
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not width:
            width = int(s.get("width", 0))
            height = int(s.get("height", 0))
        if s.get("codec_type") == "audio":
            has_audio = True

    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    if duration <= 0.0:
        # some containers (e.g. unfinalized screen recordings) omit
        # format.duration; fall back to the longest stream duration.
        for s in data.get("streams", []):
            d = s.get("duration")
            try:
                duration = max(duration, float(d)) if d else duration
            except (TypeError, ValueError):
                pass
    return ClipInfo(path, duration, width, height, has_audio)
