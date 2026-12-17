// Sin consola extra en Windows en builds de release.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod launch;
mod settings;

use launch::{Dirs, Event, Session};
use serde::Serialize;
use settings::{Problem, Settings};
use std::path::PathBuf;
use tauri::{AppHandle, Emitter, Manager, State};

/// Errores para la interfaz: el mensaje completo, con su causa.
type CmdResult<T> = Result<T, String>;

fn text(error: anyhow::Error) -> String {
    format!("{error:#}")
}

struct App {
    config: PathBuf,
    dirs: Dirs,
    session: Session,
}

impl App {
    fn new(handle: &AppHandle) -> anyhow::Result<Self> {
        let paths = handle.path();
        let local = paths.app_local_data_dir()?;
        Ok(App {
            config: paths.app_config_dir()?,
            dirs: Dirs {
                data: local.join("data"),
                cache: local.join("cache"),
                logs: local.join("logs"),
            },
            session: Session::default(),
        })
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Snapshot {
    settings: Settings,
    problems: Vec<Problem>,
    running: bool,
    version: &'static str,
    logs_dir: PathBuf,
}

#[tauri::command]
fn snapshot(app: State<App>) -> CmdResult<Snapshot> {
    let settings = Settings::load(&app.config).map_err(text)?;
    Ok(Snapshot {
        problems: settings.problems(),
        settings,
        running: app.session.running(),
        version: env!("CARGO_PKG_VERSION"),
        logs_dir: app.dirs.logs.clone(),
    })
}

/// Guarda aunque haya problemas: el jugador puede completar los campos de a uno.
#[tauri::command]
fn save_settings(app: State<App>, settings: Settings) -> CmdResult<Vec<Problem>> {
    settings.save(&app.config).map_err(text)?;
    Ok(settings.problems())
}

#[tauri::command]
fn play(handle: AppHandle, app: State<App>) -> CmdResult<PathBuf> {
    let settings = Settings::load(&app.config).map_err(text)?;
    let plan = launch::plan(&settings, &app.dirs).map_err(text)?;
    let header = format!(
        "[zorro] launcher {} · consola {} · límite de VRAM {}\n[zorro] {} {}",
        env!("CARGO_PKG_VERSION"),
        settings.console.arg(),
        settings
            .card_budget_mb
            .map_or("ninguno".into(), |mb| format!("{mb} MB")),
        plan.program.display(),
        plan.args
            .iter()
            .map(|a| a.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" "),
    );
    app.session
        .start(&plan, &app.dirs.logs, &header, move |event| {
            let name = match event {
                Event::Line { .. } => "core-line",
                Event::Exit { .. } => "core-exit",
            };
            let _ = handle.emit(name, event);
        })
        .map_err(text)
}

#[tauri::command]
fn stop(app: State<App>) -> CmdResult<()> {
    app.session.stop().map_err(text)
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|tauri_app| {
            let state = App::new(tauri_app.handle())?;
            tauri_app.manage(state);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            snapshot,
            save_settings,
            play,
            stop
        ])
        .run(tauri::generate_context!())
        .expect("No se pudo abrir el launcher de Zorro");
}
