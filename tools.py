"""Detect ffmpeg / ffprobe and fail with a clear message if missing.

The raw Windows error for a missing executable is the cryptic
'[WinError 2] The system cannot find the file specified', which looks like
a missing *video* when it actually means ffmpeg itself isn't on PATH.
This module translates that into something actionable.
"""
from __future__ import annotations

import shutil
import subprocess


class ToolsMissingError(RuntimeError):
    pass


INSTALL_HELP = (
    "ffmpeg and ffprobe are required but were not found on your PATH.\n\n"
    "Fix on Windows:\n"
    "  1. Open a terminal and run:  winget install Gyan.FFmpeg\n"
    "  2. CLOSE and reopen the app (PATH only refreshes in new windows).\n\n"
    "Or: download ffmpeg, then drop ffmpeg.exe and ffprobe.exe in the same\n"
    "folder as this app."
)


def ensure_tools() -> None:
    """Raise ToolsMissingError if ffmpeg or ffprobe can't be run."""
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        raise ToolsMissingError(
            f"Could not find: {', '.join(missing)}.\n\n{INSTALL_HELP}"
        )
    # shutil.which can pass while the binary is broken; do a real probe
    for t in ("ffmpeg", "ffprobe"):
        try:
            subprocess.run([t, "-version"], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            raise ToolsMissingError(
                f"'{t}' was found but failed to run.\n\n{INSTALL_HELP}"
            )


def tools_ok() -> bool:
    try:
        ensure_tools()
        return True
    except ToolsMissingError:
        return False
