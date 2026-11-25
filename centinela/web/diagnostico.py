"""Diagnóstico: mira los fallos en conjunto para explicar la causa probable.

Cuando Centinela vive en la misma máquina que lo que vigila, muchos fallos
tienen un origen común: el servidor se acaba de encender, Docker no
responde, se ha quedado sin internet, sin memoria o sin disco. Mejor decirlo
una vez que dejar que parezcan diez problemas distintos.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..explicaciones import ERRORES_DOCKER, es_publica
from ..monitor import Monitor
from ..sistema import Sistema
from .formato import duracion


@dataclass(frozen=True)
class Pista:
    nivel: str      # info | aviso | grave
    titulo: str
    texto: str


def diagnosticar(monitor: Monitor, sistema: Sistema) -> list[Pista]:
    config = monitor.config
    g = config.general
    pistas: list[Pista] = []
    vigiladas = [(a, c) for a in config.apps for c in a.vigiladas]
    estados = {c.clave: monitor.estado_comprobacion(c) for _, c in vigiladas}
    caidas = [(a, c) for a, c in vigiladas if estados[c.clave] == "fallo"]

    def detalle(c) -> str:
        s = monitor.seguimiento(c.clave)
        return s.resultado.detalle if s else ""

    arranque = sistema.arranque
    if monitor.en_gracia() and arranque is not None:
        pistas.append(Pista(
            "info", f"El servidor se encendió hace {duracion(time.time() - arranque)}",
            f"Durante los primeros {duracion(g.gracia_arranque)} tras encenderse, lo que aún no "
            "responde sale como «Arrancando…» y no abre incidentes: es normal que Docker y las "
            "apps tarden un poco en levantarse después de un reinicio o de un corte de luz."))

    if len(vigiladas) >= 3 and len(caidas) == len(vigiladas):
        pistas.append(Pista(
            "grave", "Falla todo a la vez",
            "Cuando caen todas las comprobaciones juntas, el problema suele ser común a todas: "
            "el servidor sin red, Docker parado, o falta de memoria o de disco. Mira el estado "
            "del servidor más abajo."))
    else:
        docker = [(a, c) for a, c in vigiladas if c.tipo == "docker"]
        docker_mal = [(a, c) for a, c in caidas
                      if c.tipo == "docker" and detalle(c).startswith(ERRORES_DOCKER)]
        if docker_mal and len(docker_mal) == len(docker):
            pistas.append(Pista(
                "grave", "Docker no responde",
                f"Fallan {_las(len(docker))} comprobaciones de contenedores con errores al hablar "
                "con Docker: el problema es el propio Docker, no cada app. Comprueba que el "
                "servicio de Docker esté en marcha."))

        publicas = [(a, c) for a, c in vigiladas if es_publica(c)]
        publicas_mal = [(a, c) for a, c in caidas if es_publica(c)]
        internas_bien = [c for _, c in vigiladas
                         if not es_publica(c) and estados[c.clave] == "ok"]
        if len(publicas) >= 2 and len(publicas_mal) == len(publicas) and internas_bien:
            pistas.append(Pista(
                "grave", "Las apps funcionan, pero no se llega a ellas desde internet",
                f"Fallan {_las(len(publicas))} páginas públicas, y lo que se comprueba desde "
                "dentro del servidor funciona. El fallo está en el camino desde internet: la "
                "conexión del servidor, el DNS, o el túnel o proxy que las publica."))
        else:
            for app, c in publicas_mal:
                internas = [x for x in app.vigiladas if not es_publica(x)]
                if internas and all(estados[x.clave] == "ok" for x in internas):
                    pistas.append(Pista(
                        "aviso", f"{app.nombre}: funciona por dentro, pero no desde internet",
                        f"Su acceso público falla ({detalle(c)}), pero sus comprobaciones "
                        "internas funcionan: la app está en marcha y lo que falla es el túnel, "
                        "el proxy o el dominio que la publica."))

    for medida in sistema.avisos:
        pistas.append(Pista(
            medida.nivel, f"{medida.nombre} del servidor: {medida.valor}", medida.explicacion))
    return pistas


def _las(n: int) -> str:
    return "las dos" if n == 2 else f"las {n}"
