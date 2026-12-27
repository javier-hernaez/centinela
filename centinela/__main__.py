"""Punto de entrada: `python3 -m centinela [orden]`."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import getpass
import logging
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

from .almacen import Almacen
from .autenticacion import MINIMO_CLAVE, Autenticacion
from .config import ErrorConfig, Rutas, cargar
from .descubrimiento import candidatos_docker
from . import avisos, sistema
from .monitor import Monitor
from .web.servidor import crear_servidor


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="centinela",
                                description="Vigila tus apps y resume su estado en un endpoint.")
    p.add_argument("--config-dir", type=Path,
                   help="carpeta de configuración (por defecto ~/.config/centinela "
                        "o CENTINELA_CONFIG_DIR)")
    p.add_argument("--data-dir", type=Path,
                   help="carpeta del historial y la clave (por defecto ~/.local/share/centinela "
                        "o CENTINELA_DATA_DIR)")
    ordenes = p.add_subparsers(dest="orden", metavar="orden")
    ordenes.add_parser("servir", help="vigila y sirve el panel y /estado (por defecto)")
    ordenes.add_parser("comprobar", help="hace una ronda ahora y sale con 1 si algo falla")
    ordenes.add_parser("descubrir", help="lista los contenedores en marcha que nadie vigila")
    clave = ordenes.add_parser("clave", help="crea o cambia la clave de administración del panel")
    clave.add_argument("--quitar", action="store_true", help="borra la clave (panel solo lectura)")
    sesiones = ordenes.add_parser("sesiones", help="lista quién tiene el panel abierto")
    sesiones.add_argument("--cerrar", action="store_true", help="cierra todas las sesiones")
    ordenes.add_parser("probar-aviso", help="manda un aviso de prueba a la dirección de [avisos]")
    ordenes.add_parser("rutas", help="muestra dónde están la configuración y los datos")
    demo = ordenes.add_parser("demo", help="panel de ejemplo con apps ficticias e historial "
                                           "simulado (no toca tu configuración)")
    demo.add_argument("--puerto", type=int, default=8020)
    args = p.parse_args(argv)

    defecto = Rutas.por_defecto()
    rutas = Rutas(args.config_dir or defecto.config, args.data_dir or defecto.datos)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        orden = args.orden or "servir"
        if orden == "demo":
            return servir_demo(args.puerto)
        rutas.preparar()
        if orden == "servir":
            return servir(rutas)
        if orden == "comprobar":
            return comprobar(rutas)
        if orden == "descubrir":
            return descubrir(rutas)
        if orden == "clave":
            with _acceso(rutas) as auth:
                return fijar_clave(auth, args.quitar)
        if orden == "sesiones":
            with _acceso(rutas) as auth:
                return ver_sesiones(auth, args.cerrar)
        if orden == "probar-aviso":
            return probar_aviso(rutas)
        print(f"configuración: {rutas.config}\napps:          {rutas.apps}\n"
              f"datos:         {rutas.datos}")
        return 0
    except ErrorConfig as e:
        print(f"error de configuración: {e}", file=sys.stderr)
        return 2


def servir(rutas: Rutas, almacen: Almacen | None = None, ejecutar=None,
           puerto: int | None = None) -> int:
    almacen = almacen or Almacen(rutas.base_de_datos)
    # La demo (con `ejecutar` simulado) no mira cuándo se encendió el servidor.
    opciones = {"ejecutar": ejecutar} if ejecutar else {"arranque": sistema.arranque}
    monitor = Monitor(rutas, almacen, **opciones)
    g = monitor.config.general
    servidor = crear_servidor(monitor, Autenticacion(rutas.datos, almacen), g.host,
                              g.puerto if puerto is None else puerto)
    parar = threading.Event()

    def terminar(*_):
        parar.set()
        monitor.despertar()
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, terminar)
    signal.signal(signal.SIGINT, terminar)

    monitor.ronda()  # así el panel no arranca vacío
    hilo = threading.Thread(target=monitor.bucle, args=(parar,), daemon=True)
    hilo.start()
    logging.info("panel en http://%s:%d/ · estado en /estado · %d apps",
                 g.host, servidor.server_port, len(monitor.config.apps))
    servidor.serve_forever()
    servidor.server_close()
    hilo.join(timeout=g.intervalo)
    almacen.cerrar()
    return 0


def servir_demo(puerto: int) -> int:
    from . import demo

    print("Preparando 90 días de historial simulado…", flush=True)
    rutas, almacen, simular = demo.preparar()
    print(f"Demo en http://127.0.0.1:{puerto}/ · clave para entrar: {demo.CLAVE_DEMO}\n"
          f"Configuración temporal en {rutas.config}", flush=True)
    return servir(rutas, almacen, simular, puerto)


def comprobar(rutas: Rutas) -> int:
    almacen = Almacen(":memory:")  # una ronda de prueba no debe ensuciar el historial
    monitor = Monitor(rutas, almacen)
    # Una sola ronda: cualquier fallo cuenta, sin esperar a que se repita.
    monitor.config = dataclasses.replace(
        monitor.config, general=dataclasses.replace(monitor.config.general, fallos_para_alerta=1))
    monitor.ronda()
    estado = monitor.instantanea()
    if not monitor.config.apps:
        print(f"No hay apps configuradas. Añádelas en {rutas.apps} o desde el panel.")
    for app in estado["apps"]:
        print(f"{app['nombre']}: {app['estado']}")
        for c in app["comprobaciones"]:
            print(f"  {c['estado']:<11} {c['nombre']:<22} {c.get('detalle', '')}")
    for aviso in estado["avisos"]:
        print(f"aviso: {aviso}")
    print(f"\nestado general: {estado['estado']}")
    return 0 if estado["estado"] == "ok" else 1


def descubrir(rutas: Rutas) -> int:
    try:
        candidatos = candidatos_docker(cargar(rutas))
    except OSError as e:
        print(f"no se puede hablar con Docker: {e}", file=sys.stderr)
        return 2
    if not candidatos:
        print("Todos los contenedores en marcha están vigilados.")
        return 0
    print("Contenedores en marcha que no vigila ninguna app:")
    for c in candidatos:
        print(f"  {c['campo']:<11} {c['valor']:<30} {c['descripcion']}")
    print("\nPuedes añadirlos desde el panel (Descubrir) o con un fichero en", rutas.apps)
    return 1


def probar_aviso(rutas: Rutas) -> int:
    destino = cargar(rutas).general.avisos
    if destino is None:
        print(f"No hay dirección de avisos: añade «url» en la sección [avisos] de {rutas.general}",
              file=sys.stderr)
        return 2
    try:
        avisos.enviar(destino, [avisos.Cambio("Prueba/aviso", False, "aviso de prueba", time.time())])
    except OSError as e:
        print(f"no se ha podido enviar: {e}", file=sys.stderr)
        return 1
    print("Aviso de prueba enviado.")
    return 0


@contextlib.contextmanager
def _acceso(rutas: Rutas) -> Iterator[Autenticacion]:
    almacen = Almacen(rutas.base_de_datos)
    try:
        yield Autenticacion(rutas.datos, almacen)
    finally:
        almacen.cerrar()


def ver_sesiones(auth: Autenticacion, cerrar: bool) -> int:
    if cerrar:
        print(f"Sesiones cerradas: {auth.cerrar_sesiones()}.")
        return 0
    lista = auth.sesiones()
    if not lista:
        print("No hay sesiones abiertas.")
    for s in lista:
        print(f"- desde {s.ip or '?'}, abierta el {_fecha(s.creada)}, usada el {_fecha(s.usada)}\n"
              f"  {s.agente or '(navegador desconocido)'}")
    return 0


def _fecha(ts: int) -> str:
    return time.strftime("%d-%m-%Y %H:%M", time.localtime(ts))


def fijar_clave(auth: Autenticacion, quitar: bool) -> int:
    if quitar:
        auth.quitar_clave()
        print("Clave borrada: el panel queda en solo lectura.")
        return 0
    clave = getpass.getpass(f"Nueva clave (mínimo {MINIMO_CLAVE} caracteres): ")
    if clave != getpass.getpass("Repítela: "):
        print("Las claves no coinciden.", file=sys.stderr)
        return 1
    try:
        auth.fijar_clave(clave)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print("Clave guardada. Las sesiones abiertas se han cerrado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
