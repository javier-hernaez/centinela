"""Latido: es la tarea la que avisa de que ha terminado, no Centinela quien mira.

Para tareas programadas en otra máquina o que no dejan ningún rastro que
comprobar. Al acabar llaman a `/latido/<clave>`; si pasa demasiado tiempo sin
que llamen, algo ha ido mal. Con `/latido/<clave>/fallo` avisan de un error
sin esperar a que venza el plazo.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from datetime import datetime

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo
from .fichero import _hace

CLAVE_VALIDA = re.compile(r"[A-Za-z0-9_-]{16,100}")


def huella(clave: str) -> str:
    """Con lo que se guardan los latidos: la clave no sale del fichero de la app."""
    return hashlib.sha256(clave.encode()).hexdigest()


def _validar(o: dict) -> None:
    if not CLAVE_VALIDA.fullmatch(o["clave"]):
        raise ErrorValidacion("«clave» debe tener entre 16 y 100 letras, números, «-» o «_»")
    if o["cada_minutos"] < 1:
        raise ErrorValidacion("«cada_minutos» tiene que ser 1 o más")
    if o.get("margen_minutos", 0) < 0:
        raise ErrorValidacion("«margen_minutos» no puede ser negativo")


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    ultimo = ctx.latido(huella(o["clave"])) if ctx.latido else None
    plazo = (o["cada_minutos"] + o.get("margen_minutos", 10)) * 60
    if ultimo is None:
        desde = ctx.latido_desde(huella(o["clave"])) if ctx.latido_desde else None
        if desde is not None and time.time() - desde > plazo:
            return Resultado(False, "sin latido: no ha avisado nunca")
        # Recién creada: no es una caída, aún no le ha tocado ejecutarse.
        return Resultado(True, "esperando el primer latido")
    edad = time.time() - ultimo.ts
    datos = {"Último latido": f"{datetime.fromtimestamp(ultimo.ts):%Y-%m-%d %H:%M}"}
    if ultimo.mensaje:
        datos["Mensaje"] = ultimo.mensaje
    if not ultimo.ok:
        return Resultado(False, "la tarea avisó de un error", datos=datos)
    if edad > plazo:
        return Resultado(False, f"sin latido desde hace {_hace(edad)}", datos=datos)
    return Resultado(True, f"último latido hace {_hace(edad)}", datos=datos)


TIPO = Tipo(
    nombre="latido",
    titulo="Latido de una tarea",
    descripcion="La propia tarea avisa al terminar. Si deja de avisar, salta la alarma.",
    campos=(
        Campo("clave", "Clave", obligatorio=True, generar=lambda: secrets.token_urlsafe(24),
              ayuda="Forma parte de la dirección a la que llama la tarea: /latido/<clave>"),
        Campo("cada_minutos", "Cada cuántos minutos se ejecuta", "entero", obligatorio=True,
              ayuda="Ejemplo: 1440 para una tarea diaria"),
        Campo("margen_minutos", "Minutos de margen", "entero", defecto=10,
              ayuda="Lo que puede retrasarse sin que sea un problema"),
    ),
    comprobar=_comprobar,
    validar=_validar,
    objetivo=lambda o: f"/latido/{o['clave']}",
)
