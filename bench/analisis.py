"""Análisis de corridas: métricas por corrida y comparación entre builds.

Sin dependencias fuera de la biblioteca estándar. No toca procesos ni
archivos del juego: solo lee lo que dejó cada corrida en su carpeta.

Fuentes de datos, en orden de preferencia:
  1. frames.csv de PresentMon: un tiempo por frame (exacto).
  2. núcleo.log: las líneas "times between presents over N frames" que el
     núcleo escribe cada pocos segundos (aproximado; sin tirones).
"""

from __future__ import annotations

import csv
import json
import math
import re
import statistics
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

# Columnas de PresentMon con el tiempo entre presents, en orden de preferencia
# (2.x y 1.x usan MsBetweenPresents; algunas versiones exportan FrameTime).
FRAME_COLUMNS = ("MsBetweenPresents", "msBetweenPresents", "FrameTime", "MsBetweenAppStart")

# Mensajes del núcleo que invalidan una corrida.
GPU_FAILURE = re.compile(
    r"DEVICE_REMOVED|DEVICE_HUNG|device removed|device hung|0x887A0005|0x887A0006|0x887A0007|TDR",
    re.IGNORECASE,
)
SCRIPT_REFUSED = "input script: refused"
SCRIPT_PLAYED = "input script: played"
CORE_WINDOW = re.compile(
    r"times between presents over (\d+) frames: shortest [\d.]+ ms, median ([\d.]+), "
    r"95th percentile ([\d.]+), 99th ([\d.]+), longest ([\d.]+);.*total interval (\d+) us"
)

# Una corrida que midió menos de esta fracción del tiempo pedido no vale.
MIN_COVERAGE = 0.9


@dataclass
class Metrics:
    fuente: str = ""  # "presentmon" o "núcleo (aproximado)"
    frames: int = 0
    duracion_s: float = 0.0
    fps_prom: float = 0.0
    p50_ms: float = math.nan
    p95_ms: float = math.nan
    p99_ms: float = math.nan
    p999_ms: float = math.nan
    max_ms: float = math.nan
    low1_fps: float = math.nan
    tirones50_min: float = math.nan
    tirones100_min: float = math.nan
    vram_base_mb: float = math.nan
    vram_mediana_mb: float = math.nan
    vram_pico_mb: float = math.nan


@dataclass
class Run:
    carpeta: Path
    build: str
    escena: str
    repeticion: int
    pedido_s: float
    valida: bool
    motivos: list[str] = field(default_factory=list)
    metricas: Metrics = field(default_factory=Metrics)
    sha256: str = ""


# ---------------------------------------------------------------- lectura


def frame_times_presentmon(path: Path) -> list[float]:
    """Tiempos entre presents, en ms, del proceso con más frames del CSV."""
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return []
    column = next((c for c in FRAME_COLUMNS if c in rows[0]), None)
    if column is None:
        raise ValueError(f"{path.name}: no tiene ninguna de las columnas {', '.join(FRAME_COLUMNS)}")
    # Si PresentMon vio más de un proceso, se queda con el que más presentó.
    key = "ProcessID" if "ProcessID" in rows[0] else None
    if key:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row[key]] = counts.get(row[key], 0) + 1
        main = max(counts, key=counts.__getitem__)
        rows = [r for r in rows if r[key] == main]
    out = []
    for row in rows:
        try:
            ms = float(row[column])
        except (TypeError, ValueError):
            continue
        if math.isfinite(ms) and ms > 0:
            out.append(ms)
    return out


def core_windows(log_text: str) -> list[dict[str, float]]:
    """Las ventanas que el núcleo reporta en su log."""
    out = []
    for m in CORE_WINDOW.finditer(log_text):
        out.append(
            {
                "frames": int(m.group(1)),
                "p50": float(m.group(2)),
                "p95": float(m.group(3)),
                "p99": float(m.group(4)),
                "max": float(m.group(5)),
                "us": int(m.group(6)),
            }
        )
    return out


def vram_samples(path: Path) -> tuple[float, list[float]]:
    """(base antes de arrancar, muestras durante la medición), en MB."""
    base, samples = math.nan, []
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                mb = float(row["mb"])
            except (KeyError, TypeError, ValueError):
                continue
            if row.get("momento") == "base":
                base = mb
            else:
                samples.append(mb)
    return base, samples


# ---------------------------------------------------------------- métricas


def percentile(sorted_ms: list[float], share: float) -> float:
    """Percentil por rango más cercano (el valor real de un frame)."""
    if not sorted_ms:
        return math.nan
    rank = max(1, math.ceil(share * len(sorted_ms)))
    return sorted_ms[rank - 1]


def frame_metrics(ms: list[float]) -> Metrics:
    m = Metrics(fuente="presentmon")
    if not ms:
        return m
    total_ms = sum(ms)
    s = sorted(ms)
    minutes = total_ms / 60000
    slowest = s[-math.ceil(len(s) / 100) :]
    m.frames = len(ms)
    m.duracion_s = total_ms / 1000
    m.fps_prom = len(ms) / (total_ms / 1000)
    m.p50_ms = percentile(s, 0.50)
    m.p95_ms = percentile(s, 0.95)
    m.p99_ms = percentile(s, 0.99)
    m.p999_ms = percentile(s, 0.999)
    m.max_ms = s[-1]
    # 1% low: 1000 / promedio del 1% más lento (redondeando hacia arriba).
    m.low1_fps = 1000 / statistics.fmean(slowest)
    m.tirones50_min = sum(1 for x in ms if x >= 50) / minutes
    m.tirones100_min = sum(1 for x in ms if x >= 100) / minutes
    return m


def core_metrics(windows: list[dict[str, float]]) -> Metrics:
    """Aproximación desde el log: el FPS es exacto; los percentiles son la
    mediana de los de cada ventana, y los tirones no se pueden saber."""
    m = Metrics(fuente="núcleo (aproximado)")
    if not windows:
        return m
    frames = sum(int(w["frames"]) for w in windows)
    us = sum(w["us"] for w in windows)
    m.frames = frames
    m.duracion_s = us / 1e6
    m.fps_prom = frames / (us / 1e6) if us else 0.0
    m.p50_ms = statistics.median(w["p50"] for w in windows)
    m.p95_ms = statistics.median(w["p95"] for w in windows)
    m.p99_ms = statistics.median(w["p99"] for w in windows)
    m.max_ms = max(w["max"] for w in windows)
    return m


def analyze_run(folder: Path) -> Run:
    info = json.loads((folder / "corrida.json").read_text(encoding="utf-8"))
    run = Run(
        carpeta=folder,
        build=info["build"],
        escena=info["escena"],
        repeticion=int(info["repeticion"]),
        pedido_s=float(info["segundos"]),
        valida=True,
        motivos=list(info.get("problemas", [])),
        sha256=info.get("sha256", ""),
    )
    log = folder / "núcleo.log"
    log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""

    frames = folder / "frames.csv"
    if frames.exists():
        try:
            run.metricas = frame_metrics(frame_times_presentmon(frames))
        except ValueError as e:
            run.motivos.append(str(e))
    else:
        windows = core_windows(log_text)
        # Solo las ventanas del tramo medido, no las de la carga.
        skip = int(info.get("ventanas_antes_de_medir", 0))
        run.metricas = core_metrics(windows[skip:])

    vram = folder / "vram.csv"
    if vram.exists():
        base, samples = vram_samples(vram)
        run.metricas.vram_base_mb = base
        if samples:
            run.metricas.vram_mediana_mb = statistics.median(samples)
            run.metricas.vram_pico_mb = max(samples)

    if GPU_FAILURE.search(log_text):
        run.motivos.append("el log del núcleo muestra una caída de GPU")
    if SCRIPT_REFUSED in log_text:
        run.motivos.append("el núcleo rechazó el script de control")
    if info.get("guion") and log_text and SCRIPT_PLAYED not in log_text:
        run.motivos.append("el núcleo no confirmó que cargó el script de control")
    if run.metricas.frames == 0:
        run.motivos.append("no hay frames medidos")
    elif run.metricas.duracion_s < MIN_COVERAGE * run.pedido_s:
        run.motivos.append(
            f"midió {run.metricas.duracion_s:.0f} s de {run.pedido_s:.0f} s pedidos"
        )
    run.valida = not run.motivos
    return run


def load_session(session: Path) -> list[Run]:
    runs = [analyze_run(p.parent) for p in sorted(session.glob("corridas/*/corrida.json"))]
    return sorted(runs, key=lambda r: (r.escena, r.repeticion, r.build))


# ---------------------------------------------------------------- comparación

# (métrica, más es mejor, etiqueta)
COMPARED = (
    ("fps_prom", True, "FPS promedio"),
    ("p50_ms", False, "p50 (ms)"),
    ("p95_ms", False, "p95 (ms)"),
    ("p99_ms", False, "p99 (ms)"),
    ("p999_ms", False, "p99.9 (ms)"),
    ("low1_fps", True, "1% low (FPS)"),
    ("tirones50_min", False, "Tirones ≥50 ms/min"),
    ("tirones100_min", False, "Tirones ≥100 ms/min"),
    ("vram_mediana_mb", False, "VRAM mediana (MB)"),
)

MIN_VALID_RUNS = 3


@dataclass
class Row:
    escena: str
    metrica: str
    etiqueta: str
    a: float
    b: float
    a_rango: tuple[float, float]
    b_rango: tuple[float, float]
    cambio_pct: float
    veredicto: str


def _values(runs: list[Run], build: str, scene: str, metric: str) -> list[float]:
    out = []
    for r in runs:
        if r.valida and r.build == build and r.escena == scene:
            v = getattr(r.metricas, metric)
            if not math.isnan(v):
                out.append(v)
    return out


def verdict(a: list[float], b: list[float], higher_better: bool) -> str:
    """Mejora o empeora solo si los rangos de las corridas no se tocan: con 3
    corridas por build, eso es más exigente que comparar medianas."""
    if len(a) < MIN_VALID_RUNS or len(b) < MIN_VALID_RUNS:
        return "faltan corridas"
    if max(b) < min(a):
        return "mejora" if not higher_better else "empeora"
    if min(b) > max(a):
        return "mejora" if higher_better else "empeora"
    return "dentro del ruido"


def compare(runs: list[Run], a: str, b: str) -> list[Row]:
    rows = []
    for scene in sorted({r.escena for r in runs}):
        for metric, higher, label in COMPARED:
            va, vb = _values(runs, a, scene, metric), _values(runs, b, scene, metric)
            if not va and not vb:
                continue
            ma = statistics.median(va) if va else math.nan
            mb = statistics.median(vb) if vb else math.nan
            change = (mb - ma) / ma * 100 if va and vb and ma else math.nan
            rows.append(
                Row(
                    escena=scene,
                    metrica=metric,
                    etiqueta=label,
                    a=ma,
                    b=mb,
                    a_rango=(min(va), max(va)) if va else (math.nan, math.nan),
                    b_rango=(min(vb), max(vb)) if vb else (math.nan, math.nan),
                    cambio_pct=change,
                    veredicto=verdict(va, vb, higher),
                )
            )
    return rows


# Metas del PRD para la primera release, por tipo de escena.
@dataclass
class Goal:
    metrica: str
    texto: str
    # Devuelve True si el cambio porcentual de B contra A cumple la meta.
    cumple: object
    # La meta pide mejorar (no solo no empeorar): exige que se note sobre el ruido.
    exige_mejora: bool = False


GOALS = {
    "manejo": (
        Goal("tirones50_min", "Tirones ≥50 ms: la mitad que A", lambda pct: pct <= -50, True),
        Goal("p99_ms", "p99: 10% menos que A", lambda pct: pct <= -10, True),
    ),
    "ciudad": (
        Goal("fps_prom", "FPS promedio: igual o mejor (tolerancia 2%)", lambda pct: pct >= -2),
        Goal("p99_ms", "p99: igual o mejor (tolerancia 2%)", lambda pct: pct <= 2),
    ),
}


def goals_for(scene: str) -> tuple[Goal, ...]:
    for prefix, goals in GOALS.items():
        if scene.startswith(prefix):
            return goals
    return ()


# ---------------------------------------------------------------- salida


def fmt(v: float, digits: int = 1) -> str:
    return "—" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{digits}f}"


def write_runs_csv(runs: list[Run], path: Path) -> None:
    names = [f.name for f in fields(Metrics)]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["escena", "build", "repeticion", "valida", "motivos", *names, "sha256", "carpeta"])
        for r in runs:
            m = asdict(r.metricas)
            w.writerow(
                [r.escena, r.build, r.repeticion, "sí" if r.valida else "no", "; ".join(r.motivos)]
                + [m[n] if isinstance(m[n], str) else round(m[n], 3) for n in names]
                + [r.sha256, r.carpeta.name]
            )


def write_compare_csv(rows: list[Row], a: str, b: str, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["escena", "metrica", f"{a}_mediana", f"{b}_mediana", f"{a}_min", f"{a}_max",
                    f"{b}_min", f"{b}_max", "cambio_pct", "veredicto"])
        for r in rows:
            w.writerow([r.escena, r.metrica, round(r.a, 3), round(r.b, 3), *(round(x, 3) for x in r.a_rango),
                        *(round(x, 3) for x in r.b_rango), round(r.cambio_pct, 2), r.veredicto])


def report(runs: list[Run], rows: list[Row], a: str, b: str, meta: dict) -> str:
    out = [f"# Informe de medición: {a} contra {b}", ""]
    out += [f"- Sesión: {meta.get('sesion', '—')}", f"- Equipo: {meta.get('equipo', '—')}",
            f"- Configuración: {meta.get('configuracion', '—')}", ""]
    same = {r.sha256 for r in runs if r.build == a} == {r.sha256 for r in runs if r.build == b}
    if same and runs and runs[0].sha256:
        out += ["> **Corrida A/A:** los dos builds son el mismo archivo. Los rangos de abajo son el "
                "ruido de esta escena en este PC; cualquier mejora futura tiene que superarlos.", ""]
    fuentes = {r.metricas.fuente for r in runs if r.metricas.fuente}
    if any("aproximado" in f for f in fuentes):
        out += ["> **Aviso:** al menos una corrida no tiene datos de PresentMon. Sus percentiles son "
                "aproximados y no hay conteo de tirones. Instala PresentMon para resultados válidos.", ""]

    invalid = [r for r in runs if not r.valida]
    out += ["## Corridas", "", f"{len(runs)} corridas, {len(runs) - len(invalid)} válidas.", ""]
    if invalid:
        out += ["Inválidas (no cuentan para la comparación; repítelas):", ""]
        out += [f"- {r.escena} · {r.build} · repetición {r.repeticion}: {'; '.join(r.motivos)}" for r in invalid]
        out += [""]

    for scene in sorted({r.escena for r in rows}):
        out += [f"## Escena: {scene}", "", f"| Métrica | {a} (mediana) | {b} (mediana) | Cambio | "
                f"Rango {a} | Rango {b} | Veredicto |", "|---|---|---|---|---|---|---|"]
        for r in (x for x in rows if x.escena == scene):
            change = "—" if math.isnan(r.cambio_pct) else f"{r.cambio_pct:+.1f}%"
            out.append(
                f"| {r.etiqueta} | {fmt(r.a)} | {fmt(r.b)} | {change} | "
                f"{fmt(r.a_rango[0])}–{fmt(r.a_rango[1])} | {fmt(r.b_rango[0])}–{fmt(r.b_rango[1])} | {r.veredicto} |"
            )
        goals = goals_for(scene)
        if goals:
            out += ["", "Metas del PRD:", ""]
            by_metric = {r.metrica: r for r in rows if r.escena == scene}
            for g in goals:
                row = by_metric.get(g.metrica)
                if row is None or math.isnan(row.cambio_pct) or row.veredicto == "faltan corridas":
                    state = "sin datos suficientes"
                else:
                    ok = g.cumple(row.cambio_pct)
                    state = "cumple" if ok else "no cumple"
                    if ok and g.exige_mejora and row.veredicto != "mejora":
                        state += " (pero dentro del ruido: repite con más corridas)"
                out.append(f"- {g.texto}: **{state}**")
        out.append("")

    out += ["## Cómo leer esto", "",
            "- La mediana resume las corridas válidas de cada build; el rango muestra la peor y la mejor.",
            "- \"Mejora\" o \"empeora\" solo aparece si los rangos no se tocan. Si se tocan, la diferencia "
            "puede ser ruido.",
            "- Cualquier \"empeora\" en una escena bloquea la release, aunque otra métrica mejore.", ""]
    return "\n".join(out)
