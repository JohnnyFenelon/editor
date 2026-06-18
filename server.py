"""BeatCut engine service — a local JSON-over-HTTP sidecar.

Wraps the existing beat-sync engine (audio/probe/assemble) behind a small API
the Tauri desktop shell talks to. Zero third-party deps: stdlib http.server.

Run (from the directory ABOVE this package):
    python -m beatcut.server --port 8765

Endpoints
    GET  /health                      -> {ok, ffmpeg, version}
    POST /probe       {path}          -> ClipInfo
    POST /beats       {path}          -> {tempo, beats, duration}
    POST /export      {project, output}  (or flat clips/audio/...) -> {job}
    GET  /jobs/<id>                   -> {state, progress, output, error}

Renders run as background jobs so the UI can show progress and never blocks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PROXY_DIR = os.path.join(tempfile.gettempdir(), "beatcut_proxies")


def make_proxy(src: str) -> str:
    """Transcode a small H.264 preview proxy so any codec plays in the WebView.

    Cached by (path, mtime, size); returns the proxy file path.
    """
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Clip not found:\n{src}")
    st = os.stat(src)
    key = hashlib.md5(f"{src}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:16]
    os.makedirs(PROXY_DIR, exist_ok=True)
    out = os.path.join(PROXY_DIR, key + ".mp4")
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    cmd = ["ffmpeg", "-y", "-i", src, "-vf", "scale=-2:720",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
           "-c:a", "aac", "-movflags", "+faststart", out]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-1500:])
    return out

from .assemble import GRADES, TRANSITIONS, assemble
from .audio import detect_beats
from .compile import ProjectError, render_project
from .project import Project
from .tools import ToolsMissingError, tools_ok
from .video import probe

VERSION = "0.1.0"


# --------------------------------------------------------------------------- #
# Job manager
# --------------------------------------------------------------------------- #
@dataclass
class Job:
    id: str
    state: str = "queued"          # queued | running | done | error
    progress: str = ""
    output: str | None = None
    error: str | None = None


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self) -> Job:
        job = Job(id=uuid.uuid4().hex[:12])
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, jid: str) -> Job | None:
        with self._lock:
            return self._jobs.get(jid)

    def update(self, jid: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(jid)
            if job:
                for k, v in fields.items():
                    setattr(job, k, v)


JOBS = Jobs()


def _run_export(job_id: str, project: Project, output: str) -> None:
    JOBS.update(job_id, state="running", progress="starting")
    try:
        render_project(
            project, output,
            progress=lambda m: JOBS.update(job_id, progress=m),
        )
        JOBS.update(job_id, state="done", output=output, progress="done")
    except (ProjectError, ToolsMissingError, FileNotFoundError, ValueError) as e:
        JOBS.update(job_id, state="error", error=str(e))
    except Exception as e:  # noqa: BLE001 - surface anything else to the UI
        JOBS.update(job_id, state="error", error=str(e))


# --------------------------------------------------------------------------- #
# Request parsing helpers
# --------------------------------------------------------------------------- #
def _project_from_payload(payload: dict) -> Project:
    """Accept either {"project": {...}} or a flat legacy body.

    Flat body: {clips:[paths], audio:path, format:{...}, settings:{...}}.
    This keeps the simple "pick clips + audio" flow working without a full
    project document.
    """
    if "project" in payload:
        return Project.from_dict(payload["project"])

    clips = payload.get("clips") or []
    audio = payload.get("audio")
    if not clips or not audio:
        raise ProjectError("Provide a 'project', or flat 'clips' + 'audio'.")

    media = [{"id": f"v{i}", "path": p, "kind": "video"}
             for i, p in enumerate(clips)]
    media.append({"id": "a0", "path": audio, "kind": "audio"})
    return Project.from_dict({
        "mode": payload.get("mode", "beatsync"),
        "format": payload.get("format"),
        "settings": payload.get("settings"),
        "media": media,
        "tracks": [
            {"kind": "video", "clips": [{"media": f"v{i}"}
                                        for i in range(len(clips))]},
            {"kind": "audio", "clips": [{"media": "a0"}]},
        ],
    })


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    server_version = f"BeatCutEngine/{VERSION}"

    # -- routing --
    def do_GET(self) -> None:
        if self.path == "/health":
            return self._json(200, {
                "ok": True, "version": VERSION,
                "ffmpeg": tools_ok(),
                "grades": list(GRADES), "transitions": TRANSITIONS,
            })
        if self.path.startswith("/jobs/"):
            job = JOBS.get(self.path[len("/jobs/"):])
            if job is None:
                return self._json(404, {"error": "no such job"})
            return self._json(200, asdict(job))
        if self.path.startswith("/preview"):
            return self._preview()
        return self._json(404, {"error": "not found"})

    def _preview(self) -> None:
        """Grab one frame: /preview?path=<file>&t=<seconds>&w=<px> -> JPEG."""
        q = parse_qs(urlsplit(self.path).query)
        path = (q.get("path") or [None])[0]
        if not path:
            return self._json(400, {"error": "missing 'path'"})
        t = (q.get("t") or ["0"])[0]
        w = (q.get("w") or ["480"])[0]
        cmd = [
            "ffmpeg", "-ss", str(float(t)), "-i", path,
            "-frames:v", "1", "-vf", f"scale={int(w)}:-2",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-",
        ]
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode != 0 or not proc.stdout:
            return self._json(404, {"error": "could not grab frame"})
        self._bytes(200, "image/jpeg", proc.stdout)

    def do_POST(self) -> None:
        try:
            payload = self._read_json()
        except ValueError as e:
            return self._json(400, {"error": f"bad JSON: {e}"})

        try:
            if self.path == "/probe":
                info = probe(payload["path"])
                return self._json(200, asdict(info))

            if self.path == "/beats":
                grid = detect_beats(payload["path"])
                return self._json(200, {
                    "tempo": round(grid.tempo, 2),
                    "duration": round(grid.duration, 3),
                    "beats": [round(b, 4) for b in grid.beats],
                })

            if self.path == "/proxy":
                return self._json(200, {"proxy": make_proxy(payload["path"])})

            if self.path == "/export":
                output = payload.get("output")
                if not output:
                    return self._json(400, {"error": "missing 'output' path"})
                project = _project_from_payload(payload)
                job = JOBS.create()
                threading.Thread(
                    target=_run_export, args=(job.id, project, output),
                    daemon=True,
                ).start()
                return self._json(202, {"job": job.id})

        except (ProjectError, ToolsMissingError) as e:
            return self._json(400, {"error": str(e)})
        except FileNotFoundError as e:
            return self._json(404, {"error": str(e)})
        except KeyError as e:
            return self._json(400, {"error": f"missing field: {e}"})
        except Exception as e:  # noqa: BLE001
            return self._json(500, {"error": str(e)})

        return self._json(404, {"error": "not found"})

    # -- io helpers --
    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _json(self, code: int, body: dict) -> None:
        self._bytes(code, "application/json", json.dumps(body).encode("utf-8"))

    def _bytes(self, code: int, ctype: str, data: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # quiet by default
        pass


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"BeatCut engine {VERSION} listening on http://{host}:{port}",
          flush=True)
    httpd.serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description="BeatCut engine service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    serve(**vars(ap.parse_args()))


if __name__ == "__main__":
    main()
