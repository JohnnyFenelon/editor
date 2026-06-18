"""The BeatCut Project Document.

A project is non-destructive JSON: media references, tracks of clips, a target
format, and render settings. The compiler ([compile.py](compile.py)) turns it
into a call to the existing ffmpeg engine in [assemble.py](assemble.py).

This is the single source of truth the desktop UI reads and writes; nothing
here touches ffmpeg directly.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Format:
    w: int = 1080
    h: int = 1920
    fps: int = 30

    @classmethod
    def from_dict(cls, d: dict | None) -> "Format":
        d = d or {}
        return cls(w=int(d.get("w", 1080)),
                   h=int(d.get("h", 1920)),
                   fps=int(d.get("fps", 30)))

    @property
    def is_original(self) -> bool:
        """w == 0 or h == 0 means 'match the source' (no reframe)."""
        return self.w <= 0 or self.h <= 0


@dataclass
class MediaItem:
    id: str
    path: str
    kind: str = "video"  # video | audio | image

    @classmethod
    def from_dict(cls, d: dict) -> "MediaItem":
        return cls(id=str(d["id"]), path=str(d["path"]),
                   kind=str(d.get("kind", "video")))


@dataclass
class Clip:
    media: str                      # MediaItem.id
    start: float = 0.0              # in-point within the source (seconds)
    end: float | None = None        # out-point; None = use whole source
    transition: str | None = None   # overrides settings.transition for this clip
    zoom: float = 1.0               # center punch-in crop (1.0 = none, 2.0 = 2x)
    mute: bool = False              # exclude this clip's own audio from the mix
    offset: float = 0.0             # timeline position (audio-track clips only)

    @classmethod
    def from_dict(cls, d: dict) -> "Clip":
        end = d.get("end")
        return cls(media=str(d["media"]),
                   start=float(d.get("start", 0.0)),
                   end=None if end is None else float(end),
                   transition=d.get("transition"),
                   zoom=float(d.get("zoom", 1.0) or 1.0),
                   mute=bool(d.get("mute", False)),
                   offset=float(d.get("offset", 0.0)))


@dataclass
class Track:
    kind: str                       # video | audio | text | caption
    clips: list[Clip] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        return cls(kind=str(d["kind"]),
                   clips=[Clip.from_dict(c) for c in d.get("clips", [])])


@dataclass
class Settings:
    beats_per_cut: int = 1
    transition: str = "random"
    grade: str = "none"

    @classmethod
    def from_dict(cls, d: dict | None) -> "Settings":
        d = d or {}
        return cls(beats_per_cut=int(d.get("beats_per_cut", 1)),
                   transition=str(d.get("transition", "random")),
                   grade=str(d.get("grade", "none")))


@dataclass
class Project:
    # "beatsync"  -> silent clips + music, auto-cut on beats (assemble.py)
    # "timeline"  -> clips in sequence keeping their own audio (timeline.py)
    mode: str = "beatsync"
    format: Format = field(default_factory=Format)
    media: list[MediaItem] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)
    template: str | None = None

    # ---- (de)serialization ----
    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        return cls(
            mode=str(d.get("mode", "beatsync")),
            format=Format.from_dict(d.get("format")),
            media=[MediaItem.from_dict(m) for m in d.get("media", [])],
            tracks=[Track.from_dict(t) for t in d.get("tracks", [])],
            settings=Settings.from_dict(d.get("settings")),
            template=d.get("template"),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    # ---- lookups ----
    def media_by_id(self, mid: str) -> MediaItem | None:
        return next((m for m in self.media if m.id == mid), None)

    def first_track(self, kind: str) -> Track | None:
        return next((t for t in self.tracks if t.kind == kind), None)
