// Client for the BeatCut Python engine sidecar (see ../../server.py).
// The Rust host spawns the engine on a local port and injects it here.

const BASE = (window as any).__BEATCUT_ENGINE__ ?? "http://127.0.0.1:8765";

export interface Health {
  ok: boolean;
  version: string;
  ffmpeg: boolean;
  grades: string[];
  transitions: string[];
}

export interface ClipInfo {
  path: string;
  duration: number;
  width: number;
  height: number;
  has_audio: boolean;
}

export interface BeatGrid {
  tempo: number;
  duration: number;
  beats: number[];
}

export interface Job {
  id: string;
  state: "queued" | "running" | "done" | "error";
  progress: string;
  output: string | null;
  error: string | null;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error ?? `HTTP ${r.status}`);
  return data as T;
}

export const engine = {
  health: async (): Promise<Health> =>
    (await fetch(`${BASE}/health`)).json(),

  probe: (path: string) => post<ClipInfo>("/probe", { path }),

  beats: (path: string) => post<BeatGrid>("/beats", { path }),

  // <img src> URL for a single frame grabbed at source-time `t`.
  previewUrl: (path: string, t: number, w = 480) =>
    `${BASE}/preview?path=${encodeURIComponent(path)}` +
    `&t=${t.toFixed(3)}&w=${w}`,

  // Transcode a small H.264 preview proxy for codecs the WebView can't play
  // (e.g. HEVC). Returns the proxy file path (cached server-side).
  proxy: (path: string) => post<{ proxy: string }>("/proxy", { path }),

  // Kicks off a render; returns a job id to poll.
  export: (project: unknown, output: string) =>
    post<{ job: string }>("/export", { project, output }),

  job: async (id: string): Promise<Job> =>
    (await fetch(`${BASE}/jobs/${id}`)).json(),

  // Poll a job to completion. Calls onProgress with each status message.
  async waitForJob(id: string, onProgress?: (j: Job) => void): Promise<Job> {
    for (;;) {
      const j = await this.job(id);
      onProgress?.(j);
      if (j.state === "done" || j.state === "error") return j;
      await new Promise((res) => setTimeout(res, 400));
    }
  },
};
