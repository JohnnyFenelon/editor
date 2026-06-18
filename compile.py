"""Compile a Project Document into a render.

Phase 1 maps the project onto the existing beat-sync engine in
[assemble.py](assemble.py): the ordered clips of the first video track plus the
first audio track's source drive `assemble()`. Later phases will emit the
ffmpeg graph directly from per-clip in/out points and transforms.
"""
from __future__ import annotations

from .assemble import GRADES, TRANSITIONS, assemble
from .project import Project
from .timeline import TimelineError, render_timeline


class ProjectError(ValueError):
    pass


def resolve_render(project: Project) -> dict:
    """Flatten a Project into keyword args for `assemble()`.

    Raises ProjectError with an actionable message if the project can't render.
    """
    video = project.first_track("video")
    if video is None or not video.clips:
        raise ProjectError("Project has no video track with clips.")

    audio = project.first_track("audio")
    if audio is None or not audio.clips:
        raise ProjectError("Project has no audio track. Add a music/voice track.")

    clip_paths: list[str] = []
    for clip in video.clips:
        item = project.media_by_id(clip.media)
        if item is None:
            raise ProjectError(f"Clip references unknown media id: {clip.media!r}")
        clip_paths.append(item.path)

    audio_item = project.media_by_id(audio.clips[0].media)
    if audio_item is None:
        raise ProjectError(f"Audio clip references unknown media id: "
                           f"{audio.clips[0].media!r}")

    s = project.settings
    if s.grade not in GRADES:
        raise ProjectError(f"Unknown color grade: {s.grade!r}. "
                           f"Options: {', '.join(GRADES)}")
    if s.transition != "random" and s.transition not in TRANSITIONS:
        raise ProjectError(f"Unknown transition: {s.transition!r}")

    return {
        "clips": clip_paths,
        "audio_path": audio_item.path,
        "width": project.format.w,
        "height": project.format.h,
        "fps": project.format.fps,
        "beats_per_cut": s.beats_per_cut,
        "transition": s.transition,
        "grade": s.grade,
    }


def render_project(project: Project, output_path: str, progress=None) -> str:
    """Render a project to `output_path`, routing by mode. Returns the path."""
    if project.mode == "timeline":
        try:
            return render_timeline(project, output_path, progress=progress)
        except TimelineError as e:
            raise ProjectError(str(e)) from e
    kwargs = resolve_render(project)
    return assemble(output_path=output_path, progress=progress, **kwargs)
