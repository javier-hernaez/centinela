"""Punto de entrada: `python -m centinela [servir|comprobar|descubrir]`."""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from .comprobaciones import docker_get
from .config import ErrorConfig, cargar
from .monitor import Monitor
from .servidor import crear_servidor

RUTA_POR_DEFECTO = Path(__file__).resolve().parent.parent / "centinela.toml"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="centinela", description="Vigila las apps del servidor.")
    p.add_argument("--config", type=Path,
                   default=Path(os.environ.get("CENTINELA_CONFIG", RUTA_POR_DEFECTO)),
                   help="fichero TOML (por defecto centinela.toml junto al código)")
    p.add_argument("orden", nargs="?", default="servir",
                   choices=["servir", "comprobar", "descubrir"],
                   help="servir: bucle + endpoint (por defecto); comprobar: una ronda y "
                        "salir; descubrir: contenedores que faltan en la configuración")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.orden == "servir":
            return servir(args.config)
        if args.orden == "comprobar":
            return comprobar(args.config)
        return descubrir(args.config)
    except ErrorConfig as e:
        print(f"error de configuración: {e}", file=sys.stderr)
        return 2


def servir(ruta: Path) -> int:
    monitor = Monitor(ruta)
    config = monitor.config
    servidor = crear_servidor(monitor, config.host, config.puerto)
    parar = threading.Event()

    def terminar(*_):
        parar.set()
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, terminar)
    signal.signal(signal.SIGINT, terminar)

    monitor.ronda()  # así el endpoint no arranca diciendo «sin datos»
    hilo = threading.Thread(target=monitor.bucle, args=(parar,), daemon=True)
    hilo.start()
    logging.info("escuchando en http://%s:%d/estado", config.host, config.puerto)
    servidor.serve_forever()
    servidor.server_close()
    return 0


def comprobar(ruta: Path) -> int:
    monitor = Monitor(ruta)
    # Una sola ronda: cualquier fallo cuenta, sin esperar a que se repita.
    monitor.config = dataclasses.replace(monitor.config, fallos_para_alerta=1)
    monitor.ronda()
    estado = monitor.instantanea()
    for app in estado["apps"]:
        print(f"{app['nombre']}: {app['estado']}")
        for c in app["comprobaciones"]:
            print(f"  {c['estado']:<11} {c['nombre']:<20} {c.get('detalle', '')}")
    print(f"\nestado general: {estado['estado']}")
    return 0 if estado["estado"] == "ok" else 1


def descubrir(ruta: Path) -> int:
    config = cargar(ruta)
    proyectos, contenedores = set(), set()
    for app in config.apps:
        for c in app.comprobaciones:
            if c.tipo == "docker":
                proyectos.add(c.opciones.get("proyecto"))
                contenedores.add(c.opciones.get("contenedor"))

    sin_vigilar = []
    for x in docker_get(config.docker, "/containers/json", config.tiempo_maximo) or []:
        nombre = x["Names"][0].lstrip("/")
        proyecto = (x.get("Labels") or {}).get("com.docker.compose.project")
        if nombre not in contenedores and proyecto not in proyectos:
            sin_vigilar.append((proyecto or "-", nombre))
    if not sin_vigilar:
        print("Todos los contenedores en marcha aparecen en la configuración.")
        return 0
    print("Contenedores en marcha que no aparecen en la configuración:")
    for proyecto, nombre in sorted(sin_vigilar):
        print(f"  proyecto {proyecto:<30} contenedor {nombre}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
