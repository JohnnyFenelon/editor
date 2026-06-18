// BeatCut Studio — Tauri host.
//
// On startup it launches the Python engine sidecar (../../server.py) and tears
// it down when the app exits. The frontend (engine.ts) talks to it over the
// local HTTP port below.
//
// Dev: runs `python -m beatcut.server` from the repo root (two levels up from
// src-tauri). For a distributable build, replace this with a PyInstaller-frozen
// binary registered as a Tauri sidecar so end users don't need Python.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::process::{Child, Command};
use std::sync::Mutex;
use tauri::Manager;

const ENGINE_PORT: &str = "8765";

struct Engine(Mutex<Option<Child>>);

fn spawn_engine() -> Option<Child> {
    // `python -m beatcut.server` must run from the dir that CONTAINS the
    // `beatcut` package (i.e. D:\editor_video), not the package itself.
    // Anchor on the compile-time manifest dir and walk up:
    //   src-tauri -> desktop -> beatcut -> editor_video
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .map(|p| p.to_path_buf());

    let python = if cfg!(windows) { "python" } else { "python3" };
    let mut cmd = Command::new(python);
    cmd.args(["-m", "beatcut.server", "--port", ENGINE_PORT]);
    if let Some(dir) = root {
        cmd.current_dir(dir);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(e) => {
            eprintln!("failed to start BeatCut engine: {e}");
            None
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Engine(Mutex::new(spawn_engine())))
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                let engine = window.state::<Engine>();
                let child = engine.0.lock().unwrap().take();
                if let Some(mut child) = child {
                    let _ = child.kill();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running BeatCut Studio");
}
