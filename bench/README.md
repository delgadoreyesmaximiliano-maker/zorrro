# Arnés de medición (R3)

Compara dos builds del núcleo (A y B) en las mismas escenas, con las mismas
rutas y ajustes, y genera un informe con FPS, p95/p99/p99.9, 1% low, tirones
por minuto y VRAM. Las corridas se alternan (A B, B A, ...) para que el
calentamiento de la máquina no favorezca a ninguno.

Nada de lo que produce va a Git: las capturas quedan en la carpeta `trabajo`
que pongas en `config.json` (por ejemplo `D:\ZorroBench`).

## 1. Lo que necesitas en el PC

- **Python 3.10 o más nuevo** (`py --version`). No usa paquetes externos.
- **PresentMon** (consola, v2): bájalo de
  <https://github.com/GameTechDev/PresentMon/releases> (el `PresentMon-*-x64.exe`).
  Necesita correr como administrador, o que tu usuario esté en el grupo
  *Usuarios del registro de rendimiento* (cierra sesión después de agregarlo).
  Revisa `PresentMon.exe --help`: el arnés usa `--process_id`, `--output_file`,
  `--timed`, `--terminate_after_timed`, `--stop_existing_session` y
  `--session_name`. Si tu versión cambia algún nombre, agrega lo que falte en
  `presentmon_args`.
- **nvidia-smi**: viene con el driver de NVIDIA.
- Tu copia del juego y una partida de prueba (no uses tu partida principal).

## 2. Preparar los dos builds

Cada build es una carpeta completa con el núcleo y sus runtimes:

```
C:\Zorro\builds\vodka-0.7.7\   ← A: el zip oficial de VODKA 0.7.7, tal cual
C:\Zorro\builds\zorro-dev\     ← B: copia de A con tu vodka.exe encima
```

Para B, en la raíz del repo:

```powershell
cargo build --release --locked -p larp
copy target\release\vodka.exe C:\Zorro\builds\zorro-dev\vodka.exe
```

Si cambiaste shaders, copia también `shader-replace`. Si armas una carpeta
desde cero, `scripts\get-runtimes.ps1` baja DLSS, FSR, Streamline y D3D12.
El arnés le pasa al núcleo `dlss\`, `fsr\`, `xess\` y `streamline\` si están
junto al `vodka.exe` (igual que el launcher), y `revisar` avisa si faltan.

**Primera sesión: A contra A.** Mientras B no tenga cambios, A y B dan el
mismo resultado salvo ruido. Corre igual la sesión: te dice cuánto ruido hay
en tu máquina y confirma que el build propio rinde lo mismo que el oficial.

## 3. Configurar

```powershell
cd bench
copy config.ejemplo.json config.json
```

Edita `config.json` con tus rutas. `config.json` está en `.gitignore`.

Para medir con los mismos ajustes gráficos que usas al jugar, exporta el plan
del launcher de VODKA e impórtalo (copia el entorno `LARP_*`, la consola y el
presupuesto de VRAM):

```powershell
vodka-launcher.exe --playtest-plan "%APPDATA%\app.skuza.vodka" > plan.json
py medir.py importar plan.json config.json
```

Para simular una tarjeta de 8 GB en la de 16 GB, pon `"limite_vram_mb": 8192`
(se pasa como `--card-budget`). Mide una sesión con límite y otra sin límite;
no mezcles las dos en un mismo informe.

## 4. Calibrar las escenas (una vez)

Cada escena es un script de control en `escenas\`. Los tiempos cuentan desde
que arranca el proceso, con la carga incluida, así que dependen de tu disco.

1. Corre una escena a mano para ver cuánto demora en llegar al punto de medir:
   ```powershell
   py medir.py correr config.json --escena manejo-rapido --repeticiones 1 --sin-calentar --manual
   ```
   Con `--manual`, el arnés espera tu Enter para empezar a medir.
2. Ajusta `espera_s` en `config.json` y los pasos del script (descomenta y
   corrige los del menú).
3. Valida el script: `py medir.py guion escenas\manejo-rapido.txt`.
   El núcleo descarta el script entero si una sola línea está mala, por eso
   conviene validarlo antes.

`ciudad-centro` no tiene pasos: carga la partida y mide con el personaje
quieto. Guarda la partida de prueba en el punto que quieras medir.

## 5. Medir

```powershell
py medir.py revisar config.json      # rutas, hashes, herramientas, scripts
py medir.py correr config.json       # sesión completa (A = primer build, B = segundo)
```

Mientras corre, no toques el PC y cierra lo que use GPU (navegador, Discord,
grabación). Cada corrida abre el juego, espera `espera_s`, mide `segundos` y lo
cierra. Con 2 escenas, 3 repeticiones y el calentamiento es cerca de una hora.

Opciones útiles: `--escena NOMBRE` (repetible), `--repeticiones N`,
`--a vodka --b zorro`, `--sin-calentar`.

## 6. Leer el resultado

Queda en `trabajo\sesiones\<fecha>-<a>-vs-<b>\`:

- `informe.md`: el resumen. Abre esto primero.
- `comparacion.csv`: A contra B por escena y métrica.
- `corridas.csv`: una fila por corrida.
- `corridas\...\`: el log del núcleo, `frames.csv` de PresentMon y `vram.csv`.

El veredicto es **mejora** o **empeora** solo cuando los rangos de A y B no se
tocan. Si se tocan, dice **dentro del ruido**. Con menos de 3 corridas
válidas dice **faltan corridas**. Una corrida se descarta si el núcleo reporta
falla de GPU, si rechazó o no ejecutó el script, o si PresentMon cubrió menos
del 90 % del tiempo.

Para rehacer el informe sin volver a medir:
`py medir.py analizar D:\ZorroBench\sesiones\<carpeta>`.

## Qué falta comprobar en Windows

- Los nombres de opciones de PresentMon de tu versión (ver punto 1).
- Los tiempos de los scripts en tu PC (punto 4).
- Que el build propio de B compile en Windows con la toolchain fijada en
  `rust-toolchain.toml`.
