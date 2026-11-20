"""Formato de números, fechas y duraciones para la web."""

from __future__ import annotations

import math
import time
from datetime import datetime


def porcentaje(r: float | None) -> str:
    if r is None:
        return "—"
    if r >= 1:
        return "100 %"
    # Se trunca: 99,999 % no debe aparecer como 100 %.
    return f"{math.floor(r * 10000) / 100:.2f} %".replace(".", ",")


def duracion(segundos: float) -> str:
    s = int(segundos)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        h, m = divmod(s // 60, 60)
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(s // 3600, 24)
    return f"{d} d {h} h" if h else f"{d} d"


def hace(ts: float) -> str:
    return "hace " + duracion(max(0, time.time() - ts))


def fecha_hora(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")


def ms(valor: float | None) -> str:
    return "—" if valor is None else f"{round(valor)} ms"
