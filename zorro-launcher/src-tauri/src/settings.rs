//! Lo que el jugador elige: dónde está el núcleo, dónde está el juego y cómo
//! arrancarlo. Se guarda en `settings.json`, dentro de la carpeta de
//! configuración propia de Zorro, nunca en la de VODKA.

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    fs, io,
    path::{Path, PathBuf},
};

const FILE: &str = "settings.json";

/// Presupuesto de VRAM aceptado, en MB. Por debajo de 2 GB el juego no carga;
/// por encima de 64 GB no hay tarjetas.
pub const CARD_BUDGET_MB: std::ops::RangeInclusive<u64> = 2048..=65536;

/// El modelo de consola que ve el juego (`--console` del núcleo).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Console {
    #[default]
    SeriesS,
    SeriesX,
}

impl Console {
    pub fn arg(self) -> &'static str {
        match self {
            Console::SeriesS => "series-s",
            Console::SeriesX => "series-x",
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Settings {
    /// El ejecutable del núcleo (hoy `vodka.exe`; después `zorro.exe`).
    pub core_exe: PathBuf,
    /// El ejecutable del juego, de la copia del propio jugador.
    pub game_exe: PathBuf,
    pub console: Console,
    /// Limita la VRAM que usa el núcleo, en MB (`--card-budget`). Sirve para
    /// simular una tarjeta de 8 GB en una de 16 GB.
    pub card_budget_mb: Option<u64>,
}

/// Un problema que impide jugar, con el campo al que se refiere.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Problem {
    pub field: &'static str,
    pub message: String,
}

impl Settings {
    /// Lee la configuración guardada; si todavía no existe, la de fábrica.
    pub fn load(dir: &Path) -> Result<Self> {
        let path = dir.join(FILE);
        match fs::read(&path) {
            Ok(bytes) => serde_json::from_slice(&bytes)
                .with_context(|| format!("No se pudo leer {}", path.display())),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Self::default()),
            Err(e) => Err(e).with_context(|| format!("No se pudo abrir {}", path.display())),
        }
    }

    /// Guarda en un archivo temporal y lo renombra, para que un corte de luz
    /// no deje la configuración a medio escribir.
    pub fn save(&self, dir: &Path) -> Result<()> {
        fs::create_dir_all(dir).with_context(|| format!("No se pudo crear {}", dir.display()))?;
        let tmp = dir.join(format!("{FILE}.tmp"));
        fs::write(&tmp, serde_json::to_vec_pretty(self)?)
            .with_context(|| format!("No se pudo escribir {}", tmp.display()))?;
        fs::rename(&tmp, dir.join(FILE)).context("No se pudo guardar la configuración")
    }

    /// Todo lo que falta o está mal. Vacío significa que se puede jugar.
    pub fn problems(&self) -> Vec<Problem> {
        let mut out = Vec::new();
        let mut add = |field, message: String| out.push(Problem { field, message });
        check_file(&self.core_exe, "el núcleo", &mut |m| add("coreExe", m));
        check_file(&self.game_exe, "el juego", &mut |m| add("gameExe", m));
        if !self.core_exe.as_os_str().is_empty() && self.core_exe == self.game_exe {
            add(
                "gameExe",
                "El juego y el núcleo no pueden ser el mismo archivo.".into(),
            );
        }
        if let Some(mb) = self.card_budget_mb
            && !CARD_BUDGET_MB.contains(&mb)
        {
            add(
                "cardBudgetMb",
                format!(
                    "El límite de VRAM tiene que estar entre {} y {} MB.",
                    CARD_BUDGET_MB.start(),
                    CARD_BUDGET_MB.end()
                ),
            );
        }
        out
    }
}

fn check_file(path: &Path, what: &str, add: &mut impl FnMut(String)) {
    if path.as_os_str().is_empty() {
        add(format!("Elige {what}."));
    } else if !path.is_absolute() {
        add(format!("La ruta de {what} tiene que ser completa."));
    } else if !path.is_file() {
        add(format!("No se encontró {what} en {}.", path.display()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn files() -> (tempfile::TempDir, PathBuf, PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let core = dir.path().join("core.exe");
        let game = dir.path().join("game.exe");
        fs::write(&core, b"").unwrap();
        fs::write(&game, b"").unwrap();
        (dir, core, game)
    }

    #[test]
    fn missing_file_reads_as_defaults_and_round_trips() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(Settings::load(dir.path()).unwrap(), Settings::default());
        let s = Settings {
            core_exe: dir.path().join("a.exe"),
            game_exe: dir.path().join("b.exe"),
            console: Console::SeriesX,
            card_budget_mb: Some(7168),
        };
        s.save(dir.path()).unwrap();
        assert_eq!(Settings::load(dir.path()).unwrap(), s);
        assert!(!dir.path().join("settings.json.tmp").exists());
    }

    #[test]
    fn unknown_and_missing_fields_keep_working() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(
            dir.path().join(FILE),
            br#"{"console":"series-x","future":1}"#,
        )
        .unwrap();
        let s = Settings::load(dir.path()).unwrap();
        assert_eq!(s.console, Console::SeriesX);
        assert_eq!(s.card_budget_mb, None);
    }

    #[test]
    fn corrupt_file_is_an_error_not_silently_reset() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join(FILE), b"{").unwrap();
        assert!(Settings::load(dir.path()).is_err());
    }

    #[test]
    fn empty_settings_ask_for_both_files() {
        let fields: Vec<_> = Settings::default()
            .problems()
            .iter()
            .map(|p| p.field)
            .collect();
        assert_eq!(fields, ["coreExe", "gameExe"]);
    }

    #[test]
    fn valid_settings_have_no_problems() {
        let (_dir, core, game) = files();
        let s = Settings {
            core_exe: core,
            game_exe: game,
            card_budget_mb: Some(8192),
            ..Default::default()
        };
        assert_eq!(s.problems(), []);
    }

    #[test]
    fn rejects_relative_missing_same_and_out_of_range() {
        let (dir, core, _) = files();
        let s = Settings {
            core_exe: core.clone(),
            game_exe: core,
            card_budget_mb: Some(1024),
            ..Default::default()
        };
        let fields: Vec<_> = s.problems().iter().map(|p| p.field).collect();
        assert_eq!(fields, ["gameExe", "cardBudgetMb"]);

        let s = Settings {
            core_exe: PathBuf::from("core.exe"),
            game_exe: dir.path().join("missing.exe"),
            ..Default::default()
        };
        let messages: Vec<_> = s.problems().into_iter().map(|p| p.message).collect();
        assert!(messages[0].contains("completa"), "{messages:?}");
        assert!(messages[1].contains("No se encontró"), "{messages:?}");
    }

    #[test]
    fn console_arguments_match_the_core() {
        assert_eq!(Console::SeriesS.arg(), "series-s");
        assert_eq!(Console::SeriesX.arg(), "series-x");
        assert_eq!(
            serde_json::to_string(&Console::SeriesX).unwrap(),
            r#""series-x""#
        );
    }
}
