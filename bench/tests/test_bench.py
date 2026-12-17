"""Tests del arnés. Corren en cualquier sistema:  python -m unittest discover -s tests"""

from __future__ import annotations

import csv
import json
import math
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import analisis  # noqa: E402
import guion  # noqa: E402
import medir  # noqa: E402

# Resultados del parser real del núcleo (script.rs compilado aparte) para
# estas mismas entradas: True si el núcleo acepta el script.
CORE_PARSER = [
    ("", True), ("# solo comentario", True), ("10s press A", True), ("10.5s press a 300", True),
    ("f900 press MENU", True), ("0s down X\n1s up x", True), ("5s stick l 0.5 -1", True),
    ("5s stick R 1 1", True), ("5s trigger r 1", True), ("5s trigger l 0", True), ("5s trigger l -0.1", False),
    ("5s stick l 1.1 0", False), ("5s stick l .5 0", True), ("5s stick l 5. 0", False),
    ("5s stick l +0.5 0", True), ("5s stick l 1e-1 0", True), ("5s stick l nan 0", False),
    ("5s stick l inf 0", False), ("5s trigger r 1_0", False), ("1_0s press A", False), ("f+5 press A", True),
    ("f-5 press A", False), ("f1.5 press A", False), ("-1s press A", False), ("+1s press A", True),
    ("1e2s press A", True), ("infs press A", False), ("nans press A", False), ("s press A", False),
    ("5 press A", False), ("5s press A 0", False), ("5s press A +10", True), ("5s press A -10", False),
    ("5s press A 1.5", False), ("5s press Z", False), ("5s press", False), ("5s hold A", False),
    ("5s stick x 0 0", False), ("5s stick l 0", False), ("5s trigger r", False),
    ("5s press A # comentario", True), ("   \t5s   press   A   ", True), ("5s press A\n6s press Q", False),
    ("5S press A", False), ("F5 press A", False), ("5s Press A", False), ("5s press left_shoulder 1000", True),
    ("5s stick L -1 -1", True), ("5s trigger R 0.000001", True), ("5s stick l 0x1 0", False),
    ("5s press A 99999999999999999999", False), ("f99999999999999999999 press A", False),
    ("1e400s press A", False),
]

WINDOW_LINE = (
    "times between presents over {n} frames: shortest 10.0 ms, median {p50}, 95th percentile {p95}, "
    "99th {p99}, longest {mx}; change from one to the next: median 0.4 ms, 95th percentile 2.0, "
    "largest 9.0; total interval {us} us"
)


class Guion(unittest.TestCase):
    def test_same_verdict_as_the_core_parser(self):
        for text, accepted in CORE_PARSER:
            with self.subTest(text=text):
                try:
                    guion.parse(text)
                    ok = True
                except ValueError:
                    ok = False
                self.assertEqual(ok, accepted)

    def test_error_names_the_line(self):
        with self.assertRaisesRegex(ValueError, "línea 2"):
            guion.parse("1s press A\n2s press Q")

    def test_example_scenes_are_valid(self):
        for path in (HERE / "escenas").glob("*.txt"):
            with self.subTest(path=path.name):
                guion.parse(path.read_text(encoding="utf-8"))

    def test_last_second_ignores_frames(self):
        steps = guion.parse("5s press A\nf99999 press B\n12.5s trigger r 0")
        self.assertEqual(guion.last_second(steps), 12.5)


class Metricas(unittest.TestCase):
    def test_frame_metrics(self):
        ms = [16.0] * 2988 + [60.0] * 10 + [120.0] * 2
        m = analisis.frame_metrics(ms)
        total_s = (2988 * 16 + 10 * 60 + 2 * 120) / 1000
        self.assertEqual(m.frames, 3000)
        self.assertAlmostEqual(m.duracion_s, total_s)
        self.assertAlmostEqual(m.fps_prom, 3000 / total_s)
        self.assertEqual(m.p50_ms, 16.0)
        self.assertEqual(m.p99_ms, 16.0)  # 12 frames lentos de 3000 son el 0.4%
        self.assertEqual(m.p999_ms, 60.0)  # rango 2997 de 3000
        self.assertEqual(m.max_ms, 120.0)
        minutes = total_s / 60
        self.assertAlmostEqual(m.tirones50_min, 12 / minutes)
        self.assertAlmostEqual(m.tirones100_min, 2 / minutes)
        # 1% low: los 30 frames más lentos (2 de 120, 10 de 60, 18 de 16).
        self.assertAlmostEqual(m.low1_fps, 1000 / ((2 * 120 + 10 * 60 + 18 * 16) / 30))

    def test_percentile_is_nearest_rank(self):
        s = list(range(1, 101))
        self.assertEqual(analisis.percentile(s, 0.99), 99)
        self.assertEqual(analisis.percentile(s, 0.5), 50)
        self.assertEqual(analisis.percentile([7.0], 0.999), 7.0)
        self.assertTrue(math.isnan(analisis.percentile([], 0.5)))

    def test_presentmon_keeps_the_main_process_and_skips_bad_rows(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "frames.csv"
            path.write_text(
                "Application,ProcessID,MsBetweenPresents\n"
                "vodka.exe,10,16.5\nvodka.exe,10,17\nvodka.exe,10,NA\nvodka.exe,10,0\n"
                "dwm.exe,4,8\nvodka.exe,10,33.4\n",
                encoding="utf-8",
            )
            self.assertEqual(analisis.frame_times_presentmon(path), [16.5, 17.0, 33.4])

    def test_presentmon_column_variants_and_missing_column(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "frames.csv"
            path.write_text("\ufeffFrameTime\n10\n20\n", encoding="utf-8")
            self.assertEqual(analisis.frame_times_presentmon(path), [10.0, 20.0])
            path.write_text("Otra\n1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "columnas"):
                analisis.frame_times_presentmon(path)

    def test_core_log_windows_give_an_approximation(self):
        log = "\n".join([
            "otra línea",
            WINDOW_LINE.format(n=300, p50=16.0, p95=18.0, p99=25.0, mx=40.0, us=5_000_000),
            WINDOW_LINE.format(n=300, p50=17.0, p95=19.0, p99=30.0, mx=70.0, us=5_000_000),
        ])
        windows = analisis.core_windows(log)
        self.assertEqual(len(windows), 2)
        m = analisis.core_metrics(windows)
        self.assertEqual(m.frames, 600)
        self.assertAlmostEqual(m.fps_prom, 60.0)
        self.assertEqual(m.p99_ms, 27.5)
        self.assertEqual(m.max_ms, 70.0)
        self.assertTrue(math.isnan(m.tirones50_min))
        self.assertIn("aproximado", m.fuente)


class Comparacion(unittest.TestCase):
    def run_with(self, build, scene, fps, p99, valid=True):
        r = analisis.Run(Path("x"), build, scene, 1, 60, valid)
        r.metricas.fps_prom, r.metricas.p99_ms = fps, p99
        return r

    def test_verdicts_need_separated_ranges_and_three_runs(self):
        self.assertEqual(analisis.verdict([10, 11, 12], [13, 14, 15], True), "mejora")
        self.assertEqual(analisis.verdict([10, 11, 12], [13, 14, 15], False), "empeora")
        self.assertEqual(analisis.verdict([10, 11, 13], [12, 14, 15], True), "dentro del ruido")
        self.assertEqual(analisis.verdict([10, 11], [13, 14, 15], True), "faltan corridas")

    def test_invalid_runs_do_not_count(self):
        runs = [self.run_with("a", "ciudad", f, 30) for f in (40, 41, 42)]
        runs += [self.run_with("b", "ciudad", f, 28) for f in (44, 45, 46)]
        runs.append(self.run_with("b", "ciudad", 10, 99, valid=False))
        rows = {r.metrica: r for r in analisis.compare(runs, "a", "b")}
        self.assertEqual(rows["fps_prom"].b, 45)
        self.assertEqual(rows["fps_prom"].veredicto, "mejora")
        self.assertAlmostEqual(rows["fps_prom"].cambio_pct, (45 - 41) / 41 * 100)
        self.assertEqual(rows["p99_ms"].veredicto, "mejora")  # 28 en todas contra 30 en todas
        self.assertNotIn("tirones50_min", rows)

    def test_report_checks_prd_goals(self):
        runs = [self.run_with("a", "ciudad-centro", f, 30) for f in (40, 41, 42)]
        runs += [self.run_with("b", "ciudad-centro", f, 29.5) for f in (40.5, 41, 41.5)]
        rows = analisis.compare(runs, "a", "b")
        text = analisis.report(runs, rows, "a", "b", {})
        self.assertIn("FPS promedio: igual o mejor (tolerancia 2%): **cumple**", text)
        self.assertIn("p99: igual o mejor (tolerancia 2%): **cumple**", text)


def write_exec(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + textwrap.dedent(body), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


@unittest.skipIf(os.name == "nt", "usa scripts de shell como núcleo falso")
class SesionCompleta(unittest.TestCase):
    """Una sesión real del arnés con un núcleo, PresentMon y nvidia-smi falsos."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        for name in ("rapido", "lento", "roto"):
            (root / name).mkdir()
        core = """\
            echo "args: $*"
            [ -n "$LARP_INPUT_SCRIPT" ] && echo "input script: played on pad slot 0, which is connected from now on"
            echo "cache=$LARP_CACHE_DIR data=$LARP_DATA_DIR heredada=$LARP_HEREDADA"
            exec sleep 60
            """
        write_exec(root / "rapido/core", core)
        write_exec(root / "lento/core", core + "# otro build\n")
        write_exec(root / "roto/core", 'echo "DXGI_ERROR_DEVICE_REMOVED"\nexit 1\n')
        # PresentMon falso: frames de 16 ms, o de 20 ms si el proceso es el núcleo "lento".
        write_exec(root / "presentmon", """\
            while [ $# -gt 0 ]; do
              case "$1" in --process_id) pid=$2; shift;; --output_file) out=$2; shift;; --timed) t=$2; shift;; esac
              shift
            done
            ms=16; tr '\\0' '\\n' < /proc/$pid/environ 2>/dev/null | grep -q 'LARP_CACHE_DIR=.*lento' && ms=20
            sleep "$t"
            echo "Application,ProcessID,MsBetweenPresents" > "$out"
            n=$(( t * 1000 / ms )); i=0
            while [ $i -lt $n ]; do echo "core,$pid,$ms" >> "$out"; i=$((i+1)); done
            echo "core,$pid,75" >> "$out"
            """)
        write_exec(root / "nvidia-smi", """\
            case "$*" in *memory.used*) echo 5120;; *) echo "GPU de prueba, 999.99, 16384 MiB";; esac
            """)
        script = root / "guion.txt"
        script.write_text("0.5s trigger r 1\n", encoding="utf-8")
        (root / "juego").mkdir()
        (root / "juego/juego.exe").write_bytes(b"")
        self.config = root / "config.json"
        self.config.write_text(json.dumps({
            "builds": {"rapido": str(root / "rapido/core"), "lento": str(root / "lento/core"),
                       "roto": str(root / "roto/core")},
            "juego": str(root / "juego/juego.exe"),
            "trabajo": str(root / "trabajo"),
            "presentmon": str(root / "presentmon"),
            "nvidia_smi": str(root / "nvidia-smi"),
            "limite_vram_mb": 8192,
            "repeticiones": 3,
            "pausa_entre_corridas_s": 0,
            "escenas": {"ciudad-centro": {"guion": "guion.txt", "espera_s": 1, "segundos": 2}},
        }), encoding="utf-8")
        os.environ["LARP_HEREDADA"] = "no debería llegar"

    def tearDown(self):
        os.environ.pop("LARP_HEREDADA", None)
        self.tmp.cleanup()

    def session(self) -> Path:
        return next((self.root / "trabajo/sesiones").iterdir())

    def test_full_session_detects_the_slower_build(self):
        code = medir.main(["correr", str(self.config), "--a", "rapido", "--b", "lento", "--sin-calentar"])
        self.assertEqual(code, 0)
        session = self.session()
        runs = sorted((session / "corridas").iterdir())
        self.assertEqual(len(runs), 6)
        # Orden alternado: A B, B A, A B.
        self.assertEqual([r.name.split("-")[-2] for r in runs], ["rapido", "lento", "lento", "rapido", "rapido", "lento"])
        log = (runs[0] / "núcleo.log").read_text(encoding="utf-8")
        self.assertIn("--console series-s --card-budget 8192", log)
        self.assertIn("input script: played", log)
        self.assertIn(f"cache={self.root / 'trabajo/cache/rapido'}", log)
        self.assertIn("heredada=\n", log)  # las LARP_ del sistema no pasan
        with (session / "corridas.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertTrue(all(r["valida"] == "sí" for r in rows), rows)
        self.assertEqual(float(rows[0]["vram_mediana_mb"]), 5120)
        report = (session / "informe.md").read_text(encoding="utf-8")
        self.assertRegex(report, r"\| FPS promedio \| [\d.]+ \| [\d.]+ \| -[\d.]+% \| .* \| empeora \|")
        self.assertIn("Tirones ≥50 ms/min", report)

    def test_a_gpu_crash_invalidates_the_run(self):
        code = medir.main(["correr", str(self.config), "--a", "rapido", "--b", "roto", "--sin-calentar",
                           "--repeticiones", "1"])
        self.assertEqual(code, 0)
        with (self.session() / "corridas.csv").open(encoding="utf-8") as f:
            rows = {r["build"]: r for r in csv.DictReader(f)}
        self.assertEqual(rows["rapido"]["valida"], "sí")
        self.assertEqual(rows["roto"]["valida"], "no")
        self.assertIn("se cerró antes de medir", rows["roto"]["motivos"])
        self.assertIn("caída de GPU", rows["roto"]["motivos"])

    def test_review_rejects_a_script_the_core_would_refuse(self):
        (self.root / "guion.txt").write_text("1s press Q\n", encoding="utf-8")
        self.assertEqual(medir.main(["revisar", str(self.config)]), 1)
        self.assertEqual(medir.main(["correr", str(self.config), "--sin-calentar"]), 1)
        self.assertFalse((self.root / "trabajo/sesiones").exists())


class Entorno(unittest.TestCase):
    def test_plan_import_keeps_settings_and_drops_paths_the_harness_owns(self):
        plan = {"adapter": "GPU", "localWarm": {
            "program": "C:/v/vodka.exe", "cwd": "C:/v",
            "args": ["run", "C:/j/juego.exe", "--execute", "--console", "series-x", "--card-budget", "7168"],
            "env": {"LARP_RESOLUTION": "1920x1080", "LARP_RT": "0", "LARP_DLSS_PATH": "C:/v/dlss",
                    "LARP_DATA_DIR": "C:/d", "LARP_QUITADA": None, "VKD3D_CONFIG": "x"}}}
        env, console, budget = medir.plan_settings(plan)
        self.assertEqual(env, {"LARP_RESOLUTION": "1920x1080", "LARP_RT": "0", "VKD3D_CONFIG": "x"})
        self.assertEqual((console, budget), ("series-x", 7168))
        self.assertEqual(medir.plan_settings({"localWarm": {"args": ["run", "x"], "env": {}}}), ({}, None, None))

    def test_importar_writes_the_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, plan = Path(d) / "config.json", Path(d) / "plan.json"
            cfg.write_text(json.dumps({"builds": {}, "entorno": {"VIEJO": "1"}}), encoding="utf-8")
            plan.write_text("\ufeff" + json.dumps({"localWarm": {"args": ["--console", "series-s"],
                                                                 "env": {"LARP_RT": "1"}}}), encoding="utf-8")
            self.assertEqual(medir.main(["importar", str(plan), str(cfg)]), 0)
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved["entorno"], {"LARP_RT": "1"})
            self.assertEqual((saved["consola"], saved["limite_vram_mb"]), ("series-s", None))

    def test_each_build_gets_its_own_runtimes(self):
        with tempfile.TemporaryDirectory() as d:
            core = Path(d) / "build/vodka.exe"
            (core.parent / "dlss").mkdir(parents=True)
            (core.parent / "dlss/nvngx_dlss.dll").write_bytes(b"")
            (core.parent / "streamline").mkdir()  # sin sl.interposer.dll: no cuenta
            (core.parent / "xess").mkdir()
            cfg = {"entorno": {"LARP_RT": "1"}, "juego": str(Path(d) / "j/juego.exe"), "datos": str(Path(d) / "datos")}
            env = medir.environment(cfg, core, Path(d) / "cache", None)
            self.assertEqual(env["LARP_DLSS_PATH"], str(core.parent / "dlss"))
            self.assertEqual(env["LARP_XESS_PATH"], str(core.parent / "xess"))
            self.assertNotIn("LARP_STREAMLINE_DIR", env)
            self.assertNotIn("LARP_FSR_PATH", env)
            self.assertNotIn("LARP_INPUT_SCRIPT", env)
            self.assertEqual(env["LARP_RT"], "1")

    def test_config_refuses_paths_the_harness_owns(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.json"
            cfg.write_text(json.dumps({"builds": {"a": "x", "b": "y"}, "juego": "j", "trabajo": d, "escenas": {},
                                       "entorno": {"LARP_DLSS_PATH": "C:/otra"}}), encoding="utf-8")
            with self.assertRaisesRegex(medir.ConfigError, "LARP_DLSS_PATH"):
                medir.load_config(cfg)


class Orden(unittest.TestCase):
    def test_runs_alternate_per_repetition(self):
        plan = medir.plan_runs(["a", "b"], ["x"], 4)
        self.assertEqual([b for _, b, _ in plan], ["a", "b", "b", "a", "a", "b", "b", "a"])


if __name__ == "__main__":
    unittest.main()
