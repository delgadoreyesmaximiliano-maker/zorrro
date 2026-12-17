# Zorro: contexto para Claude

Lee esto antes de trabajar. Al final se importa la guía heredada de VODKA
(`AGENTS.md`), que sigue vigente para el runtime, salvo donde este archivo diga
otra cosa.

## Cómo responder

- En **español chileno** (tú, nunca voseo). Textos de UI, docs y commits también.
- Directo y corto. El dueño del proyecto no es experto en Rust ni D3D12:
  explica los pasos en concreto, con comandos listos para copiar.

## Qué es Zorro

Port para PC de un juego de Xbox Series, con launcher propio. La meta es
**igualar o superar a VODKA** en el mismo PC y en las mismas escenas.

Decisión tomada (**opción B**):
- **Runtime:** parte del núcleo de VODKA v0.7.7 (commit `6a4f304`, GPL-3.0) y
  se mejora desde ahí. El binario se sigue llamando `vodka.exe` por ahora.
- **Launcher:** propio, escrito desde cero en `zorro-launcher/` (Tauri 2).
  El launcher heredado de VODKA (`launcher/`) quedó con rebranding a Zorro,
  pero es solo referencia.
- VODKA es una referencia y un punto de comparación, no "el proyecto".

Documento rector: [docs/zorro/PRD.md](docs/zorro/PRD.md) (metas, requisitos
R1–R8 del runtime, L0–L11 del launcher, fases F0–F4, riesgos y preguntas
abiertas). Actualízalo cuando cambie un estado.

## Reglas que no se rompen

- **Nunca nombrar el juego** en textos públicos (código, docs, commits,
  issues): se dice "el juego".
- **Nada del juego en el repo ni en releases**: ni archivos, ni partidas, ni
  cachés, ni capturas crudas. Los resultados de medición van fuera de Git
  (carpeta `trabajo` de `bench/config.json`, normalmente `D:\ZorroBench`).
- **Licencia GPL-3.0-or-later.** Créditos siempre a VODKA (skuza), larp/LarpCity
  y VIctory; todo arreglo traído de vodka-rdna o sixmoon lleva enlace a su PR.
- No subir datos personales del dueño del proyecto ni rutas locales privadas.
- Commits y push: solo cuando el usuario lo pida. Hoy se trabaja directo en
  `main` (es la única rama). Sin PR salvo que lo pida.
- No hacer afirmaciones de rendimiento sin medir con `bench/` (3+ corridas por
  build, rangos que no se toquen).

## Repos y máquina

- Repo: `github.com/delgadoreyesmaximiliano-maker/zorrro` (con tres "r"; el
  nombre puede cambiarse más adelante, el updater apunta a este).
- Upstream de referencia: `github.com/skuza-oss/vodka`. El tag original quedó
  local como `vodka-v0.7.7`.
- PC de desarrollo: Windows 11 (y CachyOS en dual boot), RTX 5060 Ti 16 GB,
  Ryzen 7 5700X, 32 GB RAM. Falta una tarjeta de 8 GB y una Radeon.

## Estructura relevante

| Carpeta | Qué es |
|---|---|
| `crates/`, `shaders/` | Runtime heredado de VODKA (núcleo `larp`, binario `vodka.exe`) |
| `zorro-launcher/` | Launcher propio v0.1.0 (Tauri 2, TS + Rust, workspace propio) |
| `launcher/` | Launcher heredado de VODKA con rebranding (referencia) |
| `bench/` | Arnés de medición A/B (R3), en Python sin dependencias |
| `docs/zorro/` | PRD de Zorro |
| `scripts/` | Scripts de VODKA (`get-runtimes.ps1`, etc.) |

## Contrato con el núcleo

```
vodka.exe run <exe del juego> --execute --console series-s|series-x [--card-budget MB] [-- args del juego]
```

Variables de entorno: `LARP_GAME_DIR`, `LARP_DATA_DIR`, `LARP_CACHE_DIR`,
`LARP_SHADER_REPLACE` (`<núcleo>/shader-replace`). El núcleo **no busca solo**
los runtimes: hay que pasar `LARP_DLSS_PATH` (`dlss/`, `nvngx_dlss.dll`),
`LARP_FSR_PATH` (`fsr/`), `LARP_XESS_PATH` (`xess/`) y `LARP_STREAMLINE_DIR`
(`streamline/`). Los ajustes gráficos llegan como más variables `LARP_*`;
`vodka-launcher.exe --playtest-plan <carpeta de ajustes>` imprime el plan
completo en JSON. `LARP_INPUT_SCRIPT` reproduce un control automático
(formato en `bench/guion.py`; si una línea está mala, el núcleo descarta el
script entero).

## Comandos

```powershell
# Runtime (toolchain fijada en rust-toolchain.toml: 1.98.1)
cargo build --release --locked -p larp        # → target\release\vodka.exe

# Launcher propio
cd zorro-launcher
npm install
npm test                                      # tests de la lógica (node)
cd src-tauri; cargo test; cargo clippy --all-targets; cargo fmt --check
npm run tauri dev                             # abrirlo en desarrollo

# Arnés de medición (guía completa en bench/README.md)
cd bench
py -m unittest discover -s tests              # 20 tests
py medir.py revisar config.json
py medir.py correr config.json [--escena X] [--repeticiones N] [--manual] [--sin-calentar]
py medir.py analizar <carpeta de sesión>
py medir.py importar plan.json config.json
py medir.py guion escenas\manejo-rapido.txt
```

## Estado (diciembre 2026)

Hecho y en `main`:
- Fork de VODKA 0.7.7 con historia completa y docs de Zorro.
- Rebranding del launcher heredado (L1, L3).
- `zorro-launcher` v0.1.0: elige núcleo y juego, consola, presupuesto de VRAM,
  lanza, detiene y guarda logs por sesión (conserva 10). Pasa los runtimes
  si están junto al núcleo. 15 tests de Rust y 4 de node en verde.
- `bench/`: medición con PresentMon + nvidia-smi, corridas alternadas A/B,
  informe con FPS, p95/p99/p99.9, 1% low, tirones por minuto y VRAM;
  veredicto "mejora/empeora" solo si los rangos no se tocan.

**Nada se ha probado todavía en Windows ni con el juego.** Todo lo anterior
se verificó en Linux con núcleos falsos.

## Próximos pasos

1. En Windows: compilar el núcleo y el launcher propio (R1). Si falla, arreglar.
2. Primera sesión A/A: A = zip oficial de VODKA 0.7.7, B = copia con el
   `vodka.exe` compilado del repo. Sirve para conocer el ruido y probar
   paridad (R2). Pasos en `bench/README.md`.
3. Comprobar los nombres de opciones de PresentMon (`--help`) y calibrar las
   escenas (`espera_s` y pasos de `escenas/manejo-rapido.txt`).
4. Con el ruido conocido, elegir la primera mejora (R4). Propuesta: tirones
   al manejar o preparación de shaders, que se pueden medir con 16 GB. Para
   simular 8 GB: `"limite_vram_mb": 8192` (aproximación).
5. Preguntas abiertas en el PRD: numeración de versiones, mirror en Codeberg,
   ícono e identidad visual (el ícono actual es provisorio), nombre del repo.

---

Guía heredada de VODKA (vale para el runtime; donde dice VODKA, aplícalo a
Zorro, y lo de arriba manda si hay conflicto):

@AGENTS.md
