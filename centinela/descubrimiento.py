"""Contenedores de Docker en marcha que no vigila ninguna app."""

from __future__ import annotations

from .config import Config
from .tipos.docker import listar


def candidatos_docker(config: Config) -> list[dict]:
    """Proyectos de Compose y contenedores sueltos sin vigilar.

    Cada candidato lleva el campo de la comprobación docker que lo vigilaría
    (`proyecto` o `contenedor`) y su valor. Lanza OSError si no hay Docker.
    """
    proyectos, contenedores = set(), set()
    for app in config.apps:
        for c in app.comprobaciones:
            if c.tipo == "docker":
                proyectos.add(c.opciones.get("proyecto"))
                contenedores.add(c.opciones.get("contenedor"))

    g = config.general
    por_proyecto: dict[str, list[str]] = {}
    sueltos = []
    for x in listar(g.docker, g.tiempo_maximo, todos=False):
        nombre = x["Names"][0].lstrip("/")
        proyecto = (x.get("Labels") or {}).get("com.docker.compose.project")
        if proyecto:
            por_proyecto.setdefault(proyecto, []).append(nombre)
        elif nombre not in contenedores:
            sueltos.append(nombre)

    candidatos = []
    for proyecto, nombres in sorted(por_proyecto.items()):
        if proyecto in proyectos or any(n in contenedores for n in nombres):
            continue
        candidatos.append({"nombre": proyecto, "campo": "proyecto", "valor": proyecto,
                           "descripcion": "Proyecto de Compose: " + ", ".join(sorted(nombres))})
    for nombre in sorted(sueltos):
        candidatos.append({"nombre": nombre, "campo": "contenedor", "valor": nombre,
                           "descripcion": "Contenedor suelto"})
    return candidatos
