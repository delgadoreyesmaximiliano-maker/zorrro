"""Arnés de medición de Zorro (R3 del PRD).

Uso (desde la carpeta bench/):
    python medir.py revisar  config.json        # revisa todo antes de medir
    python medir.py correr   config.json        # corre la sesión completa
    python medir.py analizar <carpeta de sesión>  # rehace el informe
    python medir.py guion    escenas/x.txt      # valida un script de control
    python medir.py importar plan.json config.json  # copia tus ajustes gráficos de VODKA

Cada corrida arranca el núcleo directo (sin launcher), con el mismo entorno
para todos los builds, en orden alternado A B / B A. PresentMon mide cada
frame y nvidia-smi la VRAM. Ver README.md.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # analisis y guion viven junto a este archivo

import analisis  # noqa: E402
import guion  # noqa: E402
WINDOWS = os.name == "nt"
POLL_S = 0.5

# Runtimes que el núcleo no busca solo: cada build usa los de su carpeta
# (variable, subcarpeta junto al núcleo, archivo que confirma que está).
RUNTIMES = (
    ("LARP_DLSS_PATH", "dlss", "nvngx_dlss.dll"),
    ("LARP_FSR_PATH", "fsr", "amd_fidelityfx_loader_dx12.dll"),
    ("LARP_XESS_PATH", "xess", None),
    ("LARP_STREAMLINE_DIR", "streamline", "sl.interposer.dll"),
)
# Variables que pone el arnés, por build y por escena.
OWNED = {"LARP_GAME_DIR", "LARP_DATA_DIR", "LARP_CACHE_DIR", "LARP_INPUT_SCRIPT", "LARP_SHADER_REPLACE",
         *(r[0] for r in RUNTIMES)}


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- configuración


def load_config(path: Path) -> dict:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"No existe {path}. Copia config.ejemplo.json y complétalo.") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} no es JSON válido (línea {e.lineno}): {e.msg}") from None
    for key in ("builds", "juego", "trabajo", "escenas"):
        if key not in cfg:
            raise ConfigError(f"Falta \"{key}\" en {path.name}.")
    if not isinstance(cfg["builds"], dict) or len(cfg["builds"]) < 2:
        raise ConfigError("\"builds\" necesita al menos dos núcleos para comparar (pueden ser el mismo archivo).")
    base = path.resolve().parent
    resolve = lambda p: str((base / p).resolve()) if p and not Path(p).is_absolute() else p  # noqa: E731
    for scene in cfg["escenas"].values():
        if scene.get("guion"):
            scene["guion"] = resolve(scene["guion"])
        scene.setdefault("espera_s", 120)
        scene.setdefault("segundos", 60)
    cfg.setdefault("consola", "series-s")
    cfg.setdefault("limite_vram_mb", None)
    cfg.setdefault("entorno", {})
    cfg.setdefault("repeticiones", 3)
    cfg.setdefault("pausa_entre_corridas_s", 15)
    cfg.setdefault("presentmon", "")
    cfg.setdefault("presentmon_args", [])
    cfg.setdefault("nvidia_smi", "nvidia-smi")
    cfg.setdefault("datos", str(Path(cfg["trabajo"]) / "datos"))
    if cfg["consola"] not in ("series-s", "series-x"):
        raise ConfigError("\"consola\" tiene que ser \"series-s\" o \"series-x\".")
    for key in cfg["entorno"]:
        if key.upper() in OWNED:
            raise ConfigError(f"\"{key}\" lo pone el arnés para cada build; sácalo de \"entorno\".")
    return cfg


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def which(tool: str) -> str | None:
    if not tool:
        return None
    if Path(tool).is_file():
        return str(Path(tool))
    return shutil.which(tool)


def gpu_info(nvidia_smi: str | None) -> str:
    if not nvidia_smi:
        return "GPU desconocida (sin nvidia-smi)"
    try:
        out = subprocess.run(
            [nvidia_smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=15, check=True,
        ).stdout.strip().splitlines()[0]
        name, driver, mem = (x.strip() for x in out.split(","))
        return f"{name} · driver {driver} · {mem}"
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return "GPU desconocida (nvidia-smi no respondió)"


def vram_used_mb(nvidia_smi: str | None) -> float | None:
    if not nvidia_smi:
        return None
    try:
        out = subprocess.run(
            [nvidia_smi, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip().splitlines()[0]
        return float(out)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def core_running(exe_names: set[str]) -> list[str]:
    """Núcleos abiertos (solo Windows): medir con otro abierto contamina todo."""
    if not WINDOWS:
        return []
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for row in csv.reader(out.splitlines()):
        if row and row[0].lower() in exe_names:
            found.append(row[0])
    return found


# ---------------------------------------------------------------- revisar


def check(cfg: dict) -> tuple[list[str], list[str], dict[str, str]]:
    """(errores, avisos, sha256 por build)."""
    errors, warnings, hashes = [], [], {}
    for name, exe in cfg["builds"].items():
        p = Path(exe)
        if not p.is_file():
            errors.append(f"Build \"{name}\": no existe {exe}")
            continue
        hashes[name] = sha256(p)
        if not (p.parent / "shader-replace").is_dir():
            warnings.append(f"Build \"{name}\": no hay carpeta shader-replace junto al núcleo")
        if not (p.parent / "dlss" / "nvngx_dlss.dll").is_file():
            warnings.append(f"Build \"{name}\": no hay dlss\\nvngx_dlss.dll junto al núcleo; correrá sin DLSS "
                            f"(instálalo con scripts\\get-runtimes.ps1 -Destination <carpeta del núcleo>)")
        if not (p.parent / "D3D12").is_dir():
            warnings.append(f"Build \"{name}\": no hay carpeta D3D12 (Agility SDK) junto al núcleo; "
                            f"instálala con scripts\\get-runtimes.ps1")
    if len(set(hashes.values())) < len(hashes):
        warnings.append("Hay builds idénticos (mismo SHA-256): esta sesión mide el ruido (A/A), no una mejora.")
    if not Path(cfg["juego"]).is_file():
        errors.append(f"No existe el ejecutable del juego: {cfg['juego']}")
    data = Path(cfg["datos"])
    if not data.is_dir():
        warnings.append(f"La carpeta de datos {data} no existe: se creará vacía, sin tu partida de prueba.")

    pm = which(cfg["presentmon"])
    if not pm:
        warnings.append("No se encontró PresentMon: los percentiles serán aproximados y no habrá conteo de "
                        "tirones. Descárgalo (ver README) y pon su ruta en \"presentmon\".")
    smi = which(cfg["nvidia_smi"])
    if not smi or vram_used_mb(smi) is None:
        warnings.append("nvidia-smi no responde: no se medirá la VRAM.")

    if not cfg["escenas"]:
        errors.append("No hay escenas en \"escenas\".")
    for name, scene in cfg["escenas"].items():
        if scene["segundos"] < 20:
            warnings.append(f"Escena \"{name}\": {scene['segundos']} s es muy poco para un p99 estable (usa 60 o más).")
        script = scene.get("guion")
        if not script:
            continue
        try:
            steps = guion.parse(Path(script).read_text(encoding="utf-8"))
        except FileNotFoundError:
            errors.append(f"Escena \"{name}\": no existe el script {script}")
            continue
        except ValueError as e:
            errors.append(f"Escena \"{name}\": el núcleo rechazaría el script ({e})")
            continue
        if not steps:
            warnings.append(f"Escena \"{name}\": el script no tiene pasos (nadie va a tocar el control).")
        elif guion.last_second(steps) > scene["espera_s"] + scene["segundos"]:
            warnings.append(f"Escena \"{name}\": el script sigue después del fin de la medición.")

    if cfg["limite_vram_mb"] is not None and not 2048 <= int(cfg["limite_vram_mb"]) <= 65536:
        errors.append("\"limite_vram_mb\" tiene que estar entre 2048 y 65536, o ser null.")
    names = {Path(e).name.lower() for e in cfg["builds"].values()}
    if running := core_running(names):
        errors.append(f"Hay un núcleo abierto ({', '.join(running)}). Ciérralo antes de medir.")
    return errors, warnings, hashes


def cmd_revisar(args) -> int:
    cfg = load_config(Path(args.config))
    errors, warnings, hashes = check(cfg)
    print(f"Equipo: {gpu_info(which(cfg['nvidia_smi']))}")
    for name, h in hashes.items():
        print(f"Build {name}: {h[:16]}…  {cfg['builds'][name]}")
    for w in warnings:
        print(f"AVISO: {w}")
    for e in errors:
        print(f"ERROR: {e}")
    if errors:
        print("\nCorrige los errores antes de medir.")
        return 1
    total = sum(s["espera_s"] + s["segundos"] + cfg["pausa_entre_corridas_s"] for s in cfg["escenas"].values())
    runs = len(cfg["escenas"]) * 2 * (cfg["repeticiones"] + 1)
    print(f"\nTodo listo. Una sesión de 2 builds son {runs} corridas (con calentamiento), "
          f"unos {total * 2 * (cfg['repeticiones'] + 1) / 60:.0f} minutos.")
    return 0


# ---------------------------------------------------------------- correr


def environment(cfg: dict, core: Path, cache: Path, script: str | None) -> dict[str, str]:
    # Sin variables LARP_ heredadas: todos los builds corren con lo mismo.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LARP_")}
    env.update({k: str(v) for k, v in cfg["entorno"].items()})
    env["LARP_GAME_DIR"] = str(Path(cfg["juego"]).parent)
    env["LARP_DATA_DIR"] = str(cfg["datos"])
    env["LARP_CACHE_DIR"] = str(cache)
    shaders = core.parent / "shader-replace"
    if shaders.is_dir():
        env["LARP_SHADER_REPLACE"] = str(shaders)
    for var, sub, marker in RUNTIMES:
        folder = core.parent / sub
        if folder.is_dir() and (marker is None or (folder / marker).is_file()):
            env[var] = str(folder)
    if script:
        env["LARP_INPUT_SCRIPT"] = script
    return env


def core_args(cfg: dict, core: Path) -> list[str]:
    args = [str(core), "run", str(cfg["juego"]), "--execute", "--console", cfg["consola"]]
    if cfg["limite_vram_mb"]:
        args += ["--card-budget", str(int(cfg["limite_vram_mb"]))]
    return args


def stop_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.kill()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def sample_vram(smi: str | None, out: Path, base: float | None, stop: threading.Event) -> None:
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["segundo", "momento", "mb"])
        if base is not None:
            w.writerow([0, "base", base])
        started = time.monotonic()
        while not stop.is_set():
            mb = vram_used_mb(smi)
            if mb is not None:
                w.writerow([round(time.monotonic() - started, 1), "medición", mb])
                f.flush()
            stop.wait(1.0)


def one_run(cfg: dict, build: str, scene_name: str, rep: int, folder: Path, hashes: dict,
            manual: bool, log=print) -> None:
    scene = cfg["escenas"][scene_name]
    core = Path(cfg["builds"][build])
    folder.mkdir(parents=True)
    cache = Path(cfg["trabajo"]) / "cache" / build
    cache.mkdir(parents=True, exist_ok=True)
    Path(cfg["datos"]).mkdir(parents=True, exist_ok=True)
    smi = which(cfg["nvidia_smi"])
    pm = which(cfg["presentmon"])
    info = {
        "build": build, "escena": scene_name, "repeticion": rep, "segundos": scene["segundos"],
        "espera_s": scene["espera_s"], "guion": scene.get("guion"), "sha256": hashes.get(build, ""),
        "inicio": datetime.now().isoformat(timespec="seconds"), "problemas": [],
        "comando": core_args(cfg, core),
    }
    problems = info["problemas"]
    base = vram_used_mb(smi)
    log_path = folder / "núcleo.log"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
    with log_path.open("wb") as core_log:
        proc = subprocess.Popen(core_args(cfg, core), cwd=core.parent, stdout=core_log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=environment(cfg, core, cache, scene.get("guion")),
                                creationflags=flags)
        try:
            if manual:
                input(f"    Ponte en posición en el juego y presiona Enter aquí. Tendrás 10 s para volver "
                      f"al juego sin tocar nada…")
                time.sleep(10)
            else:
                deadline = time.monotonic() + scene["espera_s"]
                while time.monotonic() < deadline and proc.poll() is None:
                    time.sleep(POLL_S)
            if proc.poll() is not None:
                problems.append(f"el núcleo se cerró antes de medir (código {proc.returncode})")
            else:
                text = log_path.read_text(encoding="utf-8", errors="replace")
                info["ventanas_antes_de_medir"] = len(analisis.core_windows(text))
                stop = threading.Event()
                sampler = threading.Thread(target=sample_vram, args=(smi, folder / "vram.csv", base, stop))
                sampler.start()
                try:
                    if pm:
                        cmd = [pm, "--process_id", str(proc.pid), "--output_file", str(folder / "frames.csv"),
                               "--timed", str(scene["segundos"]), "--terminate_after_timed",
                               "--stop_existing_session", "--session_name", "zorro_bench", *cfg["presentmon_args"]]
                        with (folder / "presentmon.log").open("w", encoding="utf-8") as pm_log:
                            try:
                                code = subprocess.run(cmd, stdout=pm_log, stderr=subprocess.STDOUT,
                                                      timeout=scene["segundos"] + 60).returncode
                            except subprocess.TimeoutExpired:
                                code = None
                                problems.append("PresentMon no terminó a tiempo")
                        if code not in (0, None):
                            problems.append(f"PresentMon falló (código {code}); revisa presentmon.log")
                    else:
                        deadline = time.monotonic() + scene["segundos"]
                        while time.monotonic() < deadline and proc.poll() is None:
                            time.sleep(POLL_S)
                finally:
                    stop.set()
                    sampler.join()
                if proc.poll() is not None:
                    problems.append(f"el núcleo se cerró durante la medición (código {proc.returncode})")
        finally:
            stop_tree(proc)
    info["fin"] = datetime.now().isoformat(timespec="seconds")
    (folder / "corrida.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")


def plan_runs(builds: list[str], scenes: list[str], reps: int) -> list[tuple[str, str, int]]:
    """Orden alternado por repetición (A B, B A, A B…) para repartir el
    calentamiento del PC entre los builds."""
    out = []
    for scene in scenes:
        for rep in range(1, reps + 1):
            order = builds if rep % 2 else list(reversed(builds))
            out += [(scene, b, rep) for b in order]
    return out


def cmd_correr(args) -> int:
    cfg = load_config(Path(args.config))
    a, b = args.a or list(cfg["builds"])[0], args.b or list(cfg["builds"])[1]
    for name in (a, b):
        if name not in cfg["builds"]:
            raise ConfigError(f"No hay un build llamado \"{name}\" en \"builds\".")
    if args.repeticiones:
        cfg["repeticiones"] = args.repeticiones
    scenes = args.escena or list(cfg["escenas"])
    for s in scenes:
        if s not in cfg["escenas"]:
            raise ConfigError(f"No hay una escena llamada \"{s}\".")

    errors, warnings, hashes = check(cfg)
    for w in warnings:
        print(f"AVISO: {w}")
    if errors:
        for e in errors:
            print(f"ERROR: {e}")
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    session = Path(cfg["trabajo"]) / "sesiones" / f"{stamp}-{a}-vs-{b}"
    session.mkdir(parents=True)
    meta = {
        "sesion": session.name, "a": a, "b": b, "equipo": f"{gpu_info(which(cfg['nvidia_smi']))} · "
        f"{platform.processor() or platform.machine()} · {platform.platform()}",
        "configuracion": f"consola {cfg['consola']}, límite de VRAM {cfg['limite_vram_mb'] or 'ninguno'}, "
        f"entorno {json.dumps(cfg['entorno'], ensure_ascii=False)}",
        "sha256": {a: hashes.get(a), b: hashes.get(b)}, "config": cfg,
    }
    (session / "sesion.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    runs = plan_runs([a, b], scenes, cfg["repeticiones"])
    warm = [] if args.sin_calentar else [(s, bb, 0) for s in scenes for bb in (a, b)]
    total = len(warm) + len(runs)
    print(f"Sesión {session}\n{total} corridas ({len(warm)} de calentamiento, que no cuentan).")
    for i, (scene, build, rep) in enumerate(warm + runs, start=1):
        kind = "calentamiento" if rep == 0 else f"repetición {rep}"
        print(f"[{i}/{total}] {scene} · {build} · {kind}")
        sub = "calentamiento" if rep == 0 else "corridas"
        one_run(cfg, build, scene, rep, session / sub / f"{i:02d}-{scene}-{build}-r{rep}", hashes, args.manual)
        if i < total:
            time.sleep(cfg["pausa_entre_corridas_s"])
    return analyze(session, a, b)


# ---------------------------------------------------------------- analizar


def analyze(session: Path, a: str | None = None, b: str | None = None) -> int:
    meta_path = session / "sesion.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    a, b = a or meta.get("a"), b or meta.get("b")
    runs = analisis.load_session(session)
    if not runs:
        print(f"No hay corridas en {session}.")
        return 1
    builds = sorted({r.build for r in runs})
    a, b = a or builds[0], b or builds[-1]
    rows = analisis.compare(runs, a, b)
    analisis.write_runs_csv(runs, session / "corridas.csv")
    analisis.write_compare_csv(rows, a, b, session / "comparacion.csv")
    text = analisis.report(runs, rows, a, b, meta)
    (session / "informe.md").write_text(text, encoding="utf-8")
    print(f"\nInforme: {session / 'informe.md'}\nPor corrida: {session / 'corridas.csv'}\n"
          f"Comparación: {session / 'comparacion.csv'}")
    worse = [r for r in rows if r.veredicto == "empeora"]
    invalid = [r for r in runs if not r.valida]
    if invalid:
        print(f"{len(invalid)} corrida(s) inválida(s); el informe dice por qué.")
    if worse:
        print("Hay métricas que empeoran: " + ", ".join(f"{r.escena}/{r.etiqueta}" for r in worse))
    return 0


def cmd_analizar(args) -> int:
    return analyze(Path(args.sesion), args.a, args.b)


def plan_settings(plan: dict) -> tuple[dict[str, str], str | None, int | None]:
    """Ajustes de un plan exportado por el launcher de VODKA (--playtest-plan):
    (variables de entorno sin las del arnés, consola, límite de VRAM)."""
    play = plan.get("localWarm") or plan
    env = {k: v for k, v in (play.get("env") or {}).items() if v is not None and k.upper() not in OWNED}
    args = [str(a) for a in play.get("args") or []]
    console = args[args.index("--console") + 1] if "--console" in args[:-1] else None
    budget = int(args[args.index("--card-budget") + 1]) if "--card-budget" in args[:-1] else None
    return env, console, budget


def cmd_importar(args) -> int:
    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: no se pudo leer el plan: {e}")
        return 1
    env, console, budget = plan_settings(plan)
    path = Path(args.config)
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["entorno"] = env
    if console:
        cfg["consola"] = console
    cfg["limite_vram_mb"] = budget
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Copiados {len(env)} ajustes a \"entorno\" en {path.name}"
          f"{f', consola {console}' if console else ''}, límite de VRAM {budget or 'ninguno'}.")
    for key in sorted(env):
        print(f"  {key}={env[key]}")
    return 0


def cmd_guion(args) -> int:
    try:
        steps = guion.parse(Path(args.archivo).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}")
        return 1
    print(f"Script válido: {len(steps)} pasos, el último a los {guion.last_second(steps):.1f} s.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="medir.py", description="Arnés de medición de Zorro")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("revisar", help="revisa rutas, herramientas y scripts antes de medir")
    r.add_argument("config")
    r.set_defaults(fn=cmd_revisar)
    c = sub.add_parser("correr", help="corre una sesión completa y genera el informe")
    c.add_argument("config")
    c.add_argument("--a", help="build A (por defecto, el primero de \"builds\")")
    c.add_argument("--b", help="build B (por defecto, el segundo)")
    c.add_argument("--escena", action="append", help="solo esta escena (se puede repetir)")
    c.add_argument("--repeticiones", type=int, help="corridas por build y escena (mínimo 3 para el informe)")
    c.add_argument("--sin-calentar", action="store_true", help="omite las corridas de calentamiento")
    c.add_argument("--manual", action="store_true", help="espera tu Enter en vez de \"espera_s\"")
    c.set_defaults(fn=cmd_correr)
    an = sub.add_parser("analizar", help="rehace el informe de una sesión")
    an.add_argument("sesion")
    an.add_argument("--a")
    an.add_argument("--b")
    an.set_defaults(fn=cmd_analizar)
    i = sub.add_parser("importar", help="copia los ajustes de un plan del launcher de VODKA (--playtest-plan)")
    i.add_argument("plan", help="JSON que escribió vodka-launcher.exe --playtest-plan")
    i.add_argument("config")
    i.set_defaults(fn=cmd_importar)
    g = sub.add_parser("guion", help="valida un script de control")
    g.add_argument("archivo")
    g.set_defaults(fn=cmd_guion)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except ConfigError as e:
        print(f"ERROR: {e}")
        return 1
    except KeyboardInterrupt:
        print("\nCancelado. Las corridas terminadas quedan en la carpeta de la sesión.")
        return 130


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Necesitas Python 3.10 o más nuevo.")
    sys.exit(main())
