"""BeatCut - standalone desktop GUI.

Run:  python run_gui.py
Add clips (individual files and/or a folder) + an audio track, pick options,
then Generate.
"""
from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .assemble import GRADES, TRANSITIONS, assemble
from .tools import ToolsMissingError, tools_ok

VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi")
AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")

PRESETS = {
    "9:16  Shorts / Reels / TikTok  (1080x1920)": (1080, 1920),
    "1:1   Square  (1080x1080)": (1080, 1080),
    "16:9  Landscape  (1920x1080)": (1920, 1080),
    "4:5   Portrait feed  (1080x1350)": (1080, 1350),
}

PACE = {
    "Every beat (fast)": 1,
    "Every 2 beats": 2,
    "Every 4 beats (chill)": 4,
}


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("BeatCut")
        self.geometry("620x720")
        self.minsize(620, 720)

        self.clip_paths: list[str] = []   # ordered list of individual clips
        self.audio_path = tk.StringVar()
        self.preset = tk.StringVar(value=list(PRESETS)[0])
        self.pace = tk.StringVar(value=list(PACE)[0])
        self.transition = tk.StringVar(value="random")
        self.grade = tk.StringVar(value="none")
        self.output = tk.StringVar(
            value=os.path.join(os.getcwd(), "beatcut_output.mp4"))

        self._build()
        self.after(200, self._startup_check)

    # ---------- layout helpers ----------
    def _row(self, parent, label):
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=5)
        ttk.Label(f, text=label, width=13).pack(side="left")
        return f

    def _build(self) -> None:
        pad = ttk.Frame(self, padding=16)
        pad.pack(fill="both", expand=True)

        ttk.Label(pad, text="BeatCut",
                  font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(pad, text="Auto-assemble a beat-synced edit from your clips.",
                  foreground="#666").pack(anchor="w", pady=(0, 8))

        # warning banner (hidden unless ffmpeg missing)
        self.banner = tk.Label(pad, text="", bg="#FDE2E1", fg="#8A1C1C",
                               anchor="w", justify="left", padx=10, pady=8,
                               wraplength=560)

        # ---- clips list ----
        ttk.Label(pad, text="Clips  (order = sequence)").pack(anchor="w")
        listf = ttk.Frame(pad)
        listf.pack(fill="both", expand=True, pady=(2, 4))
        self.listbox = tk.Listbox(listf, height=7, activestyle="none",
                                  selectmode="extended")
        self.listbox.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(listf, command=self.listbox.yview)
        sb.pack(side="left", fill="y")
        self.listbox.config(yscrollcommand=sb.set)

        btns = ttk.Frame(listf)
        btns.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(btns, text="Add files\u2026", command=self._add_files).pack(fill="x", pady=2)
        ttk.Button(btns, text="Add folder\u2026", command=self._add_folder).pack(fill="x", pady=2)
        ttk.Button(btns, text="Remove", command=self._remove_sel).pack(fill="x", pady=2)
        ttk.Button(btns, text="Move up", command=lambda: self._move(-1)).pack(fill="x", pady=2)
        ttk.Button(btns, text="Move down", command=lambda: self._move(1)).pack(fill="x", pady=2)
        ttk.Button(btns, text="Clear", command=self._clear).pack(fill="x", pady=2)

        # ---- audio ----
        f = self._row(pad, "Audio track")
        ttk.Entry(f, textvariable=self.audio_path).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(f, text="Browse", command=self._pick_audio).pack(side="left")

        # ---- options ----
        f = self._row(pad, "Format")
        ttk.Combobox(f, textvariable=self.preset, values=list(PRESETS),
                     state="readonly").pack(side="left", fill="x", expand=True, padx=6)
        f = self._row(pad, "Cut pace")
        ttk.Combobox(f, textvariable=self.pace, values=list(PACE),
                     state="readonly").pack(side="left", fill="x", expand=True, padx=6)
        f = self._row(pad, "Transition")
        ttk.Combobox(f, textvariable=self.transition,
                     values=["random"] + TRANSITIONS,
                     state="readonly").pack(side="left", fill="x", expand=True, padx=6)
        f = self._row(pad, "Color grade")
        ttk.Combobox(f, textvariable=self.grade, values=list(GRADES),
                     state="readonly").pack(side="left", fill="x", expand=True, padx=6)
        f = self._row(pad, "Output file")
        ttk.Entry(f, textvariable=self.output).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(f, text="Save as", command=self._pick_output).pack(side="left")

        self.go = ttk.Button(pad, text="Generate", command=self._run)
        self.go.pack(fill="x", pady=(14, 6), ipady=4)
        self.bar = ttk.Progressbar(pad, mode="indeterminate")
        self.bar.pack(fill="x")
        self.status = ttk.Label(pad, text="Ready.", foreground="#666")
        self.status.pack(anchor="w", pady=6)

    # ---------- clip list ops ----------
    def _refresh_list(self) -> None:
        self.listbox.delete(0, "end")
        for p in self.clip_paths:
            self.listbox.insert("end", os.path.basename(p))

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Select clips",
            filetypes=[("Video", " ".join("*" + e for e in VIDEO_EXTS))])
        for p in paths:
            if p not in self.clip_paths:
                self.clip_paths.append(p)
        self._refresh_list()

    def _add_folder(self) -> None:
        d = filedialog.askdirectory(title="Folder containing clips")
        if not d:
            return
        for f in sorted(os.listdir(d)):
            if f.lower().endswith(VIDEO_EXTS):
                p = os.path.join(d, f)
                if p not in self.clip_paths:
                    self.clip_paths.append(p)
        self._refresh_list()

    def _remove_sel(self) -> None:
        for i in sorted(self.listbox.curselection(), reverse=True):
            del self.clip_paths[i]
        self._refresh_list()

    def _move(self, delta: int) -> None:
        sel = list(self.listbox.curselection())
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if 0 <= j < len(self.clip_paths):
            self.clip_paths[i], self.clip_paths[j] = self.clip_paths[j], self.clip_paths[i]
            self._refresh_list()
            self.listbox.selection_set(j)

    def _clear(self) -> None:
        self.clip_paths.clear()
        self._refresh_list()

    # ---------- pickers ----------
    def _pick_audio(self) -> None:
        p = filedialog.askopenfilename(
            title="Audio track",
            filetypes=[("Audio", " ".join("*" + e for e in AUDIO_EXTS))])
        if p:
            self.audio_path.set(p)

    def _pick_output(self) -> None:
        p = filedialog.asksaveasfilename(defaultextension=".mp4",
                                         filetypes=[("MP4", "*.mp4")])
        if p:
            self.output.set(p)

    # ---------- run ----------
    def _startup_check(self) -> None:
        if not tools_ok():
            self.banner.config(text=(
                "\u26a0  ffmpeg / ffprobe not found on PATH. Generate will fail "
                "until you install it:  winget install Gyan.FFmpeg  \u2014 then "
                "reopen this app."))
            self.banner.pack(fill="x", pady=(0, 8))

    def _set_status(self, msg: str) -> None:
        self.status.config(text=msg)
        self.update_idletasks()

    def _run(self) -> None:
        if not self.clip_paths:
            messagebox.showerror("BeatCut", "Add at least one clip.")
            return
        if not self.audio_path.get():
            messagebox.showerror("BeatCut", "Pick an audio track.")
            return

        w, h = PRESETS[self.preset.get()]
        bpc = PACE[self.pace.get()]
        clips = list(self.clip_paths)
        self.go.config(state="disabled")
        self.bar.start(12)
        self._set_status(f"{len(clips)} clips. Detecting beats...")

        def work():
            try:
                assemble(
                    clips, self.audio_path.get(), self.output.get(),
                    width=w, height=h, fps=30,
                    beats_per_cut=bpc, transition=self.transition.get(),
                    grade=self.grade.get(),
                    progress=lambda m: self.after(0, self._set_status, m))
                self.after(0, self._done_ok)
            except ToolsMissingError as e:
                self.after(0, self._done_err, str(e), "ffmpeg not found")
            except Exception as e:  # noqa: BLE001
                self.after(0, self._done_err, str(e), "BeatCut - error")

        threading.Thread(target=work, daemon=True).start()

    def _done_ok(self) -> None:
        self.bar.stop()
        self.go.config(state="normal")
        self._set_status("Done.")
        if messagebox.askyesno("BeatCut", "Edit created! Open the folder?"):
            try:
                os.startfile(os.path.dirname(os.path.abspath(self.output.get())))  # type: ignore
            except Exception:
                pass

    def _done_err(self, msg: str, title: str) -> None:
        self.bar.stop()
        self.go.config(state="normal")
        self._set_status("Failed.")
        messagebox.showerror(title, msg)


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
