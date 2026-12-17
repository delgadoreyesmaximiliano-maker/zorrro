"""Valida scripts de control (LARP_INPUT_SCRIPT) con las mismas reglas que el
núcleo (crates/larp-hle/src/modules/gameinput/script.rs).

El núcleo rechaza el script entero si una sola línea está mal, y solo lo
avisa en su log: la corrida sigue, pero sin nadie manejando. Por eso se
revisa antes de correr.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BUTTONS = {
    "A", "B", "X", "Y", "MENU", "VIEW", "UP", "DOWN", "LEFT", "RIGHT",
    "LEFT_SHOULDER", "RIGHT_SHOULDER", "LEFT_STICK", "RIGHT_STICK",
}

# Números como los acepta Rust: sin guiones bajos, sin espacios, sin hex.
_FLOAT = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
_UINT = re.compile(r"\+?\d+")
_U64_MAX = 2**64 - 1


@dataclass
class Step:
    linea: int
    segundos: float | None  # None si el momento es un frame
    frame: int | None
    accion: str


def _number(word: str) -> float | None:
    return float(word) if _FLOAT.fullmatch(word) else None


def _when(word: str) -> tuple[float | None, int | None]:
    if word.startswith("f"):
        if _UINT.fullmatch(word[1:]) and int(word[1:]) <= _U64_MAX:
            return None, int(word[1:])
        raise ValueError(f"frame inválido `{word}`")
    if word.endswith("s"):
        s = _number(word[:-1])
        # Duration de Rust: finita y por debajo de u64::MAX segundos.
        if s is not None and 0 <= s < 2**64:
            return s, None
        raise ValueError(f"tiempo inválido `{word}`")
    raise ValueError(f"`{word}` no es un momento (`<segundos>s` o `f<frame>`)")


def _button(word: str) -> None:
    if word.upper() not in BUTTONS:
        raise ValueError(f"botón desconocido `{word}` (válidos: {', '.join(sorted(BUTTONS))})")


def _side(word: str) -> None:
    if word not in ("l", "L", "r", "R"):
        raise ValueError(f"`{word}` no es l ni r")


def _level(word: str, low: float) -> None:
    v = _number(word)
    if v is None or not low <= v <= 1:
        raise ValueError(f"`{word}` no es un número entre {low:g} y 1")


def _what(words: list[str]) -> str:
    match words:
        case ["press", b]:
            _button(b)
        case ["press", b, ms]:
            if not _UINT.fullmatch(ms) or not 0 < int(ms) <= _U64_MAX:
                raise ValueError(f"`{ms}` no es una duración en milisegundos")
            _button(b)
        case ["down", b] | ["up", b]:
            _button(b)
        case ["stick", s, x, y]:
            _side(s)
            _level(x, -1)
            _level(y, -1)
        case ["trigger", s, v]:
            _side(s)
            _level(v, 0)
        case _:
            raise ValueError("no es un paso (press, down, up, stick, trigger)")
    return " ".join(words)


def parse(text: str) -> list[Step]:
    """Los pasos del script. Lanza ValueError con la línea del primer error."""
    steps = []
    for i, raw in enumerate(text.splitlines(), start=1):
        words = raw.split("#", 1)[0].split()
        if not words:
            continue
        try:
            seconds, frame = _when(words[0])
            steps.append(Step(i, seconds, frame, _what(words[1:])))
        except ValueError as e:
            raise ValueError(f"línea {i}: {e}") from None
    return steps


def last_second(steps: list[Step]) -> float:
    """El último momento en segundos del script (los pasos por frame no cuentan)."""
    return max((s.segundos for s in steps if s.segundos is not None), default=0.0)
