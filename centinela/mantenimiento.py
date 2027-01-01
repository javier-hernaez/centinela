"""Ventanas de mantenimiento: ratos en los que es normal que algo no responda.

Se escriben como «04:00-05:00» (todos los días), «dom 06:00-08:00» o
«lun-vie 23:30-00:30», en la hora local del servidor. Si la ventana pasa de
medianoche, el día es el del comienzo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

DIAS = ("lun", "mar", "mie", "jue", "vie", "sab", "dom")
TODOS = frozenset(range(7))
_FORMA = re.compile(r"(?:(\S+)\s+)?(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")
_SIN_TILDES = str.maketrans("éá", "ea")


@dataclass(frozen=True)
class Ventana:
    dias: frozenset[int]    # 0 = lunes
    inicio: int             # minutos desde medianoche
    fin: int

    def activa(self, momento: datetime) -> bool:
        minuto, dia = momento.hour * 60 + momento.minute, momento.weekday()
        if self.inicio < self.fin:
            return dia in self.dias and self.inicio <= minuto < self.fin
        # Pasa de medianoche: la noche del día de comienzo o la madrugada del siguiente.
        return ((dia in self.dias and minuto >= self.inicio)
                or ((dia - 1) % 7 in self.dias and minuto < self.fin))


def leer(texto: str) -> Ventana:
    """Interpreta una ventana. ValueError, con el motivo, si no se entiende."""
    m = _FORMA.fullmatch(texto.strip().lower())
    if not m:
        raise ValueError(f"«{texto}» no es una ventana válida; ejemplo: «dom 04:00-05:00»")
    inicio, fin = _minutos(m[2], m[3], texto), _minutos(m[4], m[5], texto)
    if inicio == fin and not (int(m[2]) == 0 and int(m[4]) == 24):  # «00:00-24:00» es el día entero
        raise ValueError(f"«{texto}» empieza y acaba a la misma hora")
    return Ventana(_dias(m[1], texto), inicio, fin)


def _minutos(horas: str, minutos: str, texto: str) -> int:
    h, m = int(horas), int(minutos)
    if m > 59 or h * 60 + m > 24 * 60:
        raise ValueError(f"«{texto}» tiene una hora que no existe")
    return (h * 60 + m) % (24 * 60)


def _dias(texto: str | None, completo: str) -> frozenset[int]:
    if not texto:
        return TODOS
    dias: set[int] = set()
    for parte in texto.translate(_SIN_TILDES).split("+"):
        desde, guion, hasta = parte.partition("-")
        if desde not in DIAS or (guion and hasta not in DIAS):
            raise ValueError(f"«{completo}»: los días se escriben {', '.join(DIAS)}, "
                             "«lun-vie» o «sab+dom»")
        i, j = DIAS.index(desde), DIAS.index(hasta if guion else desde)
        dias.update((i + n) % 7 for n in range((j - i) % 7 + 1))
    return frozenset(dias)
