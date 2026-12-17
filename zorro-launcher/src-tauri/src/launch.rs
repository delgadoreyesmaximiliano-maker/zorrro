//! Arma la línea de comandos del núcleo, lo arranca y guarda su salida en un
//! log por sesión.
//!
//! El contrato con el núcleo (heredado de VODKA 0.7.7):
//! `<núcleo> run <exe del juego> --execute --console <series-s|series-x>
//! [--card-budget <MB>]`, con las carpetas en `LARP_GAME_DIR`,
//! `LARP_DATA_DIR`, `LARP_CACHE_DIR` y, si existen junto al núcleo,
//! `LARP_SHADER_REPLACE` y las carpetas de runtimes (DLSS, FSR, XeSS,
//! Streamline), que el núcleo no busca por su cuenta.

use crate::settings::Settings;
use anyhow::{Context, Result, ensure};
use serde::Serialize;
use std::{
    ffi::OsString,
    fs::{self, File},
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

/// Logs de sesión que se conservan; los más antiguos se borran.
const KEEP_LOGS: usize = 10;

/// Runtimes que el núcleo no busca solo: variable, carpeta junto al núcleo y
/// archivo que confirma que está instalado (`None`: basta la carpeta).
const RUNTIMES: [(&str, &str, Option<&str>); 4] = [
    ("LARP_DLSS_PATH", "dlss", Some("nvngx_dlss.dll")),
    (
        "LARP_FSR_PATH",
        "fsr",
        Some("amd_fidelityfx_loader_dx12.dll"),
    ),
    ("LARP_XESS_PATH", "xess", None),
    (
        "LARP_STREAMLINE_DIR",
        "streamline",
        Some("sl.interposer.dll"),
    ),
];

/// Carpetas propias de Zorro. Nunca las de VODKA ni las del juego.
#[derive(Clone, Debug)]
pub struct Dirs {
    pub data: PathBuf,
    pub cache: PathBuf,
    pub logs: PathBuf,
}

#[derive(Debug, PartialEq)]
pub struct Plan {
    pub program: PathBuf,
    pub args: Vec<OsString>,
    pub env: Vec<(&'static str, OsString)>,
    pub cwd: PathBuf,
}

pub fn plan(s: &Settings, dirs: &Dirs) -> Result<Plan> {
    let problems = s.problems();
    ensure!(problems.is_empty(), "{}", problems[0].message);
    let core_dir = s.core_exe.parent().context("El núcleo no tiene carpeta")?;
    let game_dir = s.game_exe.parent().context("El juego no tiene carpeta")?;

    let mut args: Vec<OsString> = vec![
        "run".into(),
        s.game_exe.clone().into(),
        "--execute".into(),
        "--console".into(),
        s.console.arg().into(),
    ];
    if let Some(mb) = s.card_budget_mb {
        args.extend(["--card-budget".into(), mb.to_string().into()]);
    }

    let mut env = vec![
        ("LARP_GAME_DIR", game_dir.as_os_str().to_owned()),
        ("LARP_DATA_DIR", dirs.data.as_os_str().to_owned()),
        ("LARP_CACHE_DIR", dirs.cache.as_os_str().to_owned()),
    ];
    let shaders = core_dir.join("shader-replace");
    if shaders.is_dir() {
        env.push(("LARP_SHADER_REPLACE", shaders.into_os_string()));
    }
    for (var, sub, marker) in RUNTIMES {
        let dir = core_dir.join(sub);
        if dir.is_dir() && marker.is_none_or(|m| dir.join(m).is_file()) {
            env.push((var, dir.into_os_string()));
        }
    }
    Ok(Plan {
        program: s.core_exe.clone(),
        args,
        env,
        cwd: core_dir.to_owned(),
    })
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Stream {
    Stdout,
    Stderr,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Event {
    Line {
        stream: Stream,
        text: String,
    },
    /// `code` es `None` cuando el proceso terminó por una señal o se detuvo.
    Exit {
        code: Option<i32>,
    },
}

/// Una sesión en curso. Se puede detener desde otro hilo.
#[derive(Clone, Default)]
pub struct Session {
    child: Arc<Mutex<Option<Child>>>,
}

impl Session {
    pub fn running(&self) -> bool {
        self.child.lock().unwrap().is_some()
    }

    pub fn stop(&self) -> Result<()> {
        if let Some(child) = self.child.lock().unwrap().as_mut() {
            child.kill().context("No se pudo detener el núcleo")?;
        }
        Ok(())
    }

    /// Arranca el núcleo. Cada línea de salida va al log y a `on_event`; al
    /// terminar, llega un `Event::Exit`. Devuelve la ruta del log.
    pub fn start(
        &self,
        plan: &Plan,
        logs: &Path,
        header: &str,
        on_event: impl Fn(Event) + Send + Sync + 'static,
    ) -> Result<PathBuf> {
        let mut slot = self.child.lock().unwrap();
        ensure!(slot.is_none(), "El juego ya está corriendo.");

        fs::create_dir_all(logs).with_context(|| format!("No se pudo crear {}", logs.display()))?;
        prune_logs(logs, KEEP_LOGS - 1)?;
        let path = logs.join(log_name(SystemTime::now()));
        let mut file =
            File::create(&path).with_context(|| format!("No se pudo crear {}", path.display()))?;
        writeln!(file, "{header}")?;

        let mut cmd = Command::new(&plan.program);
        cmd.args(&plan.args)
            .envs(plan.env.iter().map(|(k, v)| (*k, v)))
            .current_dir(&plan.cwd)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        hide_console(&mut cmd);
        let mut child = cmd
            .spawn()
            .with_context(|| format!("No se pudo arrancar {}", plan.program.display()))?;

        let log = Arc::new(Mutex::new(file));
        let on_event = Arc::new(on_event);
        let readers = [
            pipe(child.stdout.take(), Stream::Stdout, &log, &on_event),
            pipe(child.stderr.take(), Stream::Stderr, &log, &on_event),
        ];
        *slot = Some(child);
        drop(slot);

        let session = self.clone();
        thread::spawn(move || {
            let code = session.wait();
            for reader in readers.into_iter().flatten() {
                let _ = reader.join();
            }
            if let Ok(mut file) = log.lock() {
                let _ = writeln!(file, "[zorro] el núcleo terminó: {}", describe(code));
            }
            on_event(Event::Exit { code });
        });
        Ok(path)
    }

    /// Espera sin bloquear el candado, para que `stop` pueda entrar.
    fn wait(&self) -> Option<i32> {
        loop {
            {
                let mut slot = self.child.lock().unwrap();
                let child = slot.as_mut()?;
                match child.try_wait() {
                    Ok(Some(status)) => {
                        *slot = None;
                        return status.code();
                    }
                    Ok(None) => {}
                    Err(_) => {
                        *slot = None;
                        return None;
                    }
                }
            }
            thread::sleep(Duration::from_millis(100));
        }
    }
}

fn pipe(
    source: Option<impl Read + Send + 'static>,
    stream: Stream,
    log: &Arc<Mutex<File>>,
    on_event: &Arc<impl Fn(Event) + Send + Sync + 'static>,
) -> Option<thread::JoinHandle<()>> {
    let source = source?;
    let log = Arc::clone(log);
    let on_event = Arc::clone(on_event);
    Some(thread::spawn(move || {
        let mut reader = BufReader::new(source);
        let mut buf = Vec::new();
        // Se lee por bytes: el núcleo puede escribir texto que no es UTF-8.
        while reader.read_until(b'\n', &mut buf).is_ok_and(|n| n > 0) {
            let text = String::from_utf8_lossy(&buf)
                .trim_end_matches(['\r', '\n'])
                .to_owned();
            buf.clear();
            if let Ok(mut file) = log.lock() {
                let _ = writeln!(file, "{text}");
            }
            on_event(Event::Line { stream, text });
        }
    }))
}

fn describe(code: Option<i32>) -> String {
    match code {
        Some(0) => "sin errores (código 0)".into(),
        Some(c) => format!("código {c} (0x{:08X})", c as u32),
        None => "detenido".into(),
    }
}

fn log_name(now: SystemTime) -> String {
    let secs = now
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    format!("sesion-{secs}.log")
}

/// Deja como máximo `keep` logs de sesión, borrando los más antiguos. Solo
/// toca archivos con el nombre de Zorro.
fn prune_logs(dir: &Path, keep: usize) -> Result<()> {
    let mut logs: Vec<(u64, PathBuf)> = fs::read_dir(dir)?
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().into_string().ok()?;
            let secs = name
                .strip_prefix("sesion-")?
                .strip_suffix(".log")?
                .parse()
                .ok()?;
            Some((secs, e.path()))
        })
        .collect();
    logs.sort();
    let extra = logs.len().saturating_sub(keep);
    for (_, path) in logs.into_iter().take(extra) {
        fs::remove_file(&path).with_context(|| format!("No se pudo borrar {}", path.display()))?;
    }
    Ok(())
}

#[cfg(windows)]
fn hide_console(cmd: &mut Command) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    cmd.creation_flags(CREATE_NO_WINDOW);
}

#[cfg(not(windows))]
fn hide_console(_: &mut Command) {}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::settings::Console;
    use std::sync::mpsc;

    fn setup() -> (tempfile::TempDir, Settings, Dirs) {
        let dir = tempfile::tempdir().unwrap();
        let core = dir.path().join("core/core.exe");
        let game = dir.path().join("game/game.exe");
        fs::create_dir_all(core.parent().unwrap()).unwrap();
        fs::create_dir_all(game.parent().unwrap()).unwrap();
        fs::write(&core, b"").unwrap();
        fs::write(&game, b"").unwrap();
        let dirs = Dirs {
            data: dir.path().join("zorro/data"),
            cache: dir.path().join("zorro/cache"),
            logs: dir.path().join("zorro/logs"),
        };
        let s = Settings {
            core_exe: core,
            game_exe: game,
            ..Default::default()
        };
        (dir, s, dirs)
    }

    #[test]
    fn plan_follows_the_core_contract() {
        let (dir, mut s, dirs) = setup();
        s.console = Console::SeriesX;
        s.card_budget_mb = Some(7168);
        let p = plan(&s, &dirs).unwrap();
        assert_eq!(p.program, s.core_exe);
        assert_eq!(p.cwd, dir.path().join("core"));
        let args: Vec<_> = p
            .args
            .iter()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        let game = s.game_exe.to_string_lossy();
        assert_eq!(
            args,
            [
                "run",
                &game,
                "--execute",
                "--console",
                "series-x",
                "--card-budget",
                "7168"
            ]
        );
        let names: Vec<_> = p.env.iter().map(|(k, _)| *k).collect();
        assert_eq!(names, ["LARP_GAME_DIR", "LARP_DATA_DIR", "LARP_CACHE_DIR"]);
        assert_eq!(p.env[0].1, dir.path().join("game").into_os_string());
        assert_eq!(p.env[1].1, dirs.data.clone().into_os_string());
    }

    #[test]
    fn shader_replace_is_passed_only_when_present() {
        let (dir, s, dirs) = setup();
        fs::create_dir(dir.path().join("core/shader-replace")).unwrap();
        let p = plan(&s, &dirs).unwrap();
        assert_eq!(p.env.last().unwrap().0, "LARP_SHADER_REPLACE");
        assert!(
            !plan(&s, &dirs)
                .unwrap()
                .args
                .iter()
                .any(|a| a == "--card-budget")
        );
    }

    #[test]
    fn runtimes_beside_the_core_are_passed_when_installed() {
        let (dir, s, dirs) = setup();
        let core = dir.path().join("core");
        fs::create_dir(core.join("dlss")).unwrap();
        fs::write(core.join("dlss/nvngx_dlss.dll"), b"").unwrap();
        fs::create_dir(core.join("streamline")).unwrap(); // sin sl.interposer.dll
        fs::create_dir(core.join("xess")).unwrap();
        let p = plan(&s, &dirs).unwrap();
        let get = |k: &str| p.env.iter().find(|(n, _)| *n == k).map(|(_, v)| v.clone());
        assert_eq!(
            get("LARP_DLSS_PATH"),
            Some(core.join("dlss").into_os_string())
        );
        assert_eq!(
            get("LARP_XESS_PATH"),
            Some(core.join("xess").into_os_string())
        );
        assert_eq!(get("LARP_STREAMLINE_DIR"), None);
        assert_eq!(get("LARP_FSR_PATH"), None);
    }

    #[test]
    fn plan_refuses_invalid_settings() {
        let (_dir, _, dirs) = setup();
        let err = plan(&Settings::default(), &dirs).unwrap_err();
        assert!(err.to_string().contains("núcleo"), "{err}");
    }

    #[test]
    fn prune_keeps_the_newest_and_ignores_other_files() {
        let dir = tempfile::tempdir().unwrap();
        for secs in [5, 1, 3, 4, 2] {
            fs::write(dir.path().join(format!("sesion-{secs}.log")), b"").unwrap();
        }
        fs::write(dir.path().join("otro.log"), b"").unwrap();
        prune_logs(dir.path(), 2).unwrap();
        let mut left: Vec<_> = fs::read_dir(dir.path())
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        left.sort();
        assert_eq!(left, ["otro.log", "sesion-4.log", "sesion-5.log"]);
    }

    #[test]
    fn exit_codes_are_readable() {
        assert_eq!(describe(Some(0)), "sin errores (código 0)");
        assert_eq!(
            describe(Some(-1073740791)),
            "código -1073740791 (0xC0000409)"
        );
        assert_eq!(describe(None), "detenido");
    }

    /// Los tests que escriben un núcleo falso y lo lanzan corren de a uno: si
    /// otro test lanza un proceso mientras este escribe el script, ese proceso
    /// hereda el archivo abierto y Linux rechaza ejecutarlo ("Text file busy").
    #[cfg(unix)]
    static SPAWN: Mutex<()> = Mutex::new(());

    #[cfg(unix)]
    fn fake_core(dir: &Path, body: &str) -> PathBuf {
        use std::os::unix::fs::PermissionsExt;
        let path = dir.join("fake-core");
        fs::write(&path, format!("#!/bin/sh\n{body}\n")).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
        path
    }

    #[cfg(unix)]
    #[test]
    fn session_streams_output_logs_it_and_reports_exit() {
        let _serial = SPAWN.lock().unwrap_or_else(|e| e.into_inner());
        let dir = tempfile::tempdir().unwrap();
        let core = fake_core(
            dir.path(),
            "echo \"args: $*\"; echo \"game: $LARP_GAME_DIR\"; echo oops >&2; printf 'sin salto'; exit 3",
        );
        let plan = Plan {
            program: core,
            args: vec!["run".into(), "x".into()],
            env: vec![("LARP_GAME_DIR", "/juego".into())],
            cwd: dir.path().to_owned(),
        };
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let session = Session::default();
        let log = session
            .start(
                &plan,
                &dir.path().join("logs"),
                "[zorro] prueba",
                move |e| tx.lock().unwrap().send(e).unwrap(),
            )
            .unwrap();
        let mut lines = Vec::new();
        let code = loop {
            match rx.recv_timeout(Duration::from_secs(10)).unwrap() {
                Event::Line { stream, text } => lines.push((stream, text)),
                Event::Exit { code } => break code,
            }
        };
        assert_eq!(code, Some(3));
        assert!(!session.running());
        assert!(lines.contains(&(Stream::Stdout, "args: run x".into())));
        assert!(lines.contains(&(Stream::Stdout, "game: /juego".into())));
        assert!(lines.contains(&(Stream::Stderr, "oops".into())));
        assert!(lines.contains(&(Stream::Stdout, "sin salto".into())));
        let text = fs::read_to_string(log).unwrap();
        assert!(text.starts_with("[zorro] prueba\n"), "{text}");
        assert!(text.contains("oops") && text.contains("código 3"), "{text}");
    }

    #[cfg(unix)]
    #[test]
    fn session_refuses_a_second_start_and_can_stop() {
        let _serial = SPAWN.lock().unwrap_or_else(|e| e.into_inner());
        let dir = tempfile::tempdir().unwrap();
        let plan = Plan {
            program: fake_core(dir.path(), "exec sleep 30"),
            args: vec![],
            env: vec![],
            cwd: dir.path().to_owned(),
        };
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let session = Session::default();
        let logs = dir.path().join("logs");
        session
            .start(&plan, &logs, "", move |e| {
                tx.lock().unwrap().send(e).unwrap()
            })
            .unwrap();
        assert!(session.running());
        assert!(session.start(&plan, &logs, "", |_| {}).is_err());
        session.stop().unwrap();
        let exit = loop {
            if let Event::Exit { code } = rx.recv_timeout(Duration::from_secs(10)).unwrap() {
                break code;
            }
        };
        assert_eq!(exit, None);
        assert!(!session.running());
    }
}
