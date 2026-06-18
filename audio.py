"""Beat detection for BeatCut.

Wraps librosa to extract beat timestamps (and tempo) from an audio file.
These timestamps become the cut points for the assembled edit.
"""
from __future__ import annotations

from dataclasses import dataclass

import librosa
import numpy as np


@dataclass
class BeatGrid:
    tempo: float            # estimated BPM
    beats: list[float]      # beat timestamps in seconds
    duration: float         # full audio duration in seconds

    def cut_points(self, beats_per_cut: int = 1) -> list[float]:
        """Boundaries to cut on, taking every `beats_per_cut`-th beat.

        Always starts at 0.0 and ends at the audio duration so the edit
        covers the whole track.
        """
        if beats_per_cut < 1:
            beats_per_cut = 1
        pts = [0.0] + self.beats[::beats_per_cut]
        if not pts or pts[-1] < self.duration:
            pts.append(self.duration)
        # de-dupe and sort defensively
        pts = sorted(set(round(p, 4) for p in pts))
        return pts


def detect_beats(audio_path: str, tightness: int = 100) -> BeatGrid:
    """Detect beats in an audio file.

    `tightness` controls how strictly librosa locks onto a steady tempo;
    higher = more regular spacing (good for electronic/trend audio).
    """
    y, sr = librosa.load(audio_path, sr=None, mono=True)
    duration = float(librosa.get_duration(y=y, sr=sr))

    tempo, beat_frames = librosa.beat.beat_track(
        y=y, sr=sr, tightness=tightness, units="frames"
    )
    beat_times = librosa.frames_to_time(beat_frames, sr=sr)

    tempo_val = float(np.atleast_1d(tempo)[0])
    beats = [float(t) for t in beat_times if 0.0 < float(t) < duration]
    return BeatGrid(tempo=tempo_val, beats=beats, duration=duration)


if __name__ == "__main__":
    import sys

    grid = detect_beats(sys.argv[1])
    print(f"tempo ~ {grid.tempo:.1f} BPM, {len(grid.beats)} beats, "
          f"{grid.duration:.1f}s")
