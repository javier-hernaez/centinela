"""Comprobación de systemd: la unidad está activa."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo

PROPIEDADES = ("LoadState", "ActiveState", "SubState", "ActiveEnterTimestamp", "NRestarts", "Description")


def _validar(o: dict) -> None:
    if o["unidad"].startswith("-"):
        raise ErrorValidacion("«unidad» no es un nombre de unidad válido")


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    if shutil.which("systemctl") is None:
        return Resultado(False, "systemd no está disponible en este equipo")
    orden = ["systemctl"]
    if o.get("usuario", False):
        orden.append("--user")
    orden += ["show", "--property=" + ",".join(PROPIEDADES), "--", o["unidad"]]
    salida = subprocess.run(orden, capture_output=True, text=True, timeout=ctx.tiempo_maximo)
    props = dict(linea.split("=", 1) for linea in salida.stdout.splitlines() if "=" in linea)

    estado = props.get("ActiveState") or "desconocida"
    datos = {"Estado": f"{estado} ({props.get('SubState', '?')})"}
    if props.get("Description"):
        datos["Descripción"] = props["Description"]
    if props.get("NRestarts", "").isdigit():
        datos["Reinicios"] = props["NRestarts"]
    activa_desde = _fecha(props.get("ActiveEnterTimestamp", ""))
    if activa_desde and estado == "active":
        datos["Activa desde"] = f"{activa_desde:%Y-%m-%d %H:%M}"
    if props.get("LoadState") == "not-found" or salida.returncode != 0:
        return Resultado(False, "la unidad no existe", datos=datos)
    return Resultado(estado == "active", f"unidad {estado}", datos=datos)


def _fecha(texto: str) -> datetime | None:
    # Formato de systemd: «Fri 2026-11-20 17:49:36 CET».
    partes = texto.split()
    if len(partes) < 3:
        return None
    try:
        return datetime.strptime(f"{partes[1]} {partes[2]}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


TIPO = Tipo(
    nombre="systemd",
    titulo="Servicio de systemd",
    descripcion="La unidad está activa (servicios del sistema o del usuario).",
    campos=(
        Campo("unidad", "Unidad", obligatorio=True, ayuda="Ejemplo: cloudflared.service"),
        Campo("usuario", "Es una unidad de usuario (systemctl --user)", "booleano", defecto=False),
    ),
    comprobar=_comprobar,
    validar=_validar,
    objetivo=lambda o: ("--user " if o.get("usuario") else "") + o["unidad"],
)
