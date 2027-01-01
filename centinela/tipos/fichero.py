"""Comprobación de un fichero: existe y se ha actualizado hace poco.

Sirve para tareas que no tienen puerto ni servicio en marcha, como una copia
de seguridad nocturna que al terminar escribe un fichero de estado. Si el
fichero es un objeto JSON, sus valores simples se enseñan en el detalle.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo

# Lo que se lee como mucho del fichero para buscar texto o interpretar el JSON.
LECTURA_MAXIMA = 64 * 1024
DATOS_JSON_MAXIMOS = 12
# Un reloj que baila unos minutos es normal; una fecha de mañana taparía días sin copia.
ADELANTO_ADMITIDO = 5 * 60


def _validar(o: dict) -> None:
    if o.get("horas_maximas", 26) < 1:
        raise ErrorValidacion("«horas_maximas» debe ser 1 o más")


def _hace(segundos: float) -> str:
    s = max(0, int(segundos))
    if s < 3600:
        return f"{s // 60} min"
    if s < 2 * 86400:
        return f"{s // 3600} h"
    return f"{s // 86400} días"


def _datos_json(texto: str) -> dict[str, str]:
    try:
        contenido = json.loads(texto)
    except ValueError:
        return {}
    if not isinstance(contenido, dict):
        return {}
    datos = {}
    for clave, valor in contenido.items():
        if isinstance(valor, bool):
            valor = "sí" if valor else "no"
        if isinstance(valor, (str, int, float)) and len(datos) < DATOS_JSON_MAXIMOS:
            datos[str(clave)] = str(valor)
    return datos


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    ruta = Path(o["ruta"]).expanduser()
    st = ruta.stat()
    edad = time.time() - st.st_mtime
    datos = {"Modificado": f"{datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}"}

    with open(ruta, encoding="utf-8", errors="replace") as f:
        texto = f.read(LECTURA_MAXIMA)
    datos.update(_datos_json(texto))

    maximo = o.get("horas_maximas", 26)
    if edad < -ADELANTO_ADMITIDO:
        return Resultado(False, "con fecha del futuro", datos=datos)
    if edad > maximo * 3600:
        return Resultado(False, f"sin actualizar desde hace {_hace(edad)}", datos=datos)
    if o.get("contiene") and o["contiene"] not in texto:
        return Resultado(False, "falta el texto esperado", datos=datos)
    return Resultado(True, f"actualizado hace {_hace(edad)}", datos=datos)


TIPO = Tipo(
    nombre="fichero",
    titulo="Fichero reciente",
    descripcion="Un fichero existe y se ha actualizado hace poco (copias de seguridad, "
                "tareas programadas…).",
    campos=(
        Campo("ruta", "Ruta del fichero", obligatorio=True,
              ayuda="Ejemplo: ~/.local/share/copias/estado.json"),
        Campo("horas_maximas", "Horas máximas sin actualizarse", "entero", defecto=26),
        Campo("contiene", "Texto que debe aparecer en el fichero (opcional)",
              ayuda='Ejemplo: "resultado": "ok"'),
    ),
    comprobar=_comprobar,
    validar=_validar,
    objetivo=lambda o: o["ruta"],
)
