"""Comprobación TCP: el puerto acepta conexiones."""

from __future__ import annotations

import socket
import time

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo


def _validar(o: dict) -> None:
    if not 1 <= o["puerto"] <= 65535:
        raise ErrorValidacion("«puerto» debe estar entre 1 y 65535")


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    inicio = time.monotonic()
    with socket.create_connection((o["host"], o["puerto"]), timeout=ctx.tiempo_maximo):
        ms = round((time.monotonic() - inicio) * 1000)
    return Resultado(True, "puerto abierto", ms)


TIPO = Tipo(
    nombre="tcp",
    titulo="Puerto TCP",
    descripcion="El puerto acepta conexiones (bases de datos, servicios sin HTTP…).",
    campos=(
        Campo("host", "Host", obligatorio=True, defecto="127.0.0.1"),
        Campo("puerto", "Puerto", "entero", obligatorio=True),
    ),
    comprobar=_comprobar,
    mide_latencia=True,
    validar=_validar,
    objetivo=lambda o: f"{o['host']}:{o['puerto']}",
)
