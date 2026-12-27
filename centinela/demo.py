"""Modo de demostración: apps ficticias con 90 días de historial simulado.

Todo vive en una carpeta temporal y en una base de datos en memoria: no
toca la configuración real ni hace peticiones a ningún sitio.
"""

from __future__ import annotations

import random
import tempfile
import time
from pathlib import Path
from typing import Callable

from .almacen import GLOBAL, Almacen
from .autenticacion import Autenticacion
from .config import Rutas, escribir_atomico, guardar_app, interpretar_app
from .tipos import TIPOS, Contexto, Resultado

CLAVE_DEMO = "demo-de-centinela"

APPS = {
    "tienda": {
        "nombre": "Tienda online", "grupo": "Aplicaciones",
        "descripcion": "Catálogo, carrito y pedidos",
        "comprobacion": [
            {"nombre": "web", "tipo": "http", "url": "https://tienda.example.com/"},
            {"nombre": "api", "tipo": "http", "url": "https://tienda.example.com/api/salud"},
            {"nombre": "contenedores", "tipo": "docker", "proyecto": "tienda"},
        ]},
    "pagos": {
        "nombre": "API de pagos", "grupo": "Aplicaciones",
        "descripcion": "Cobros con tarjeta y reembolsos",
        "comprobacion": [
            {"nombre": "api", "tipo": "http", "url": "https://pagos.example.com/salud"},
            {"nombre": "base de datos", "tipo": "tcp", "host": "127.0.0.1", "puerto": 5432},
        ]},
    "boletin": {
        "nombre": "Boletín", "grupo": "Aplicaciones",
        "descripcion": "Envío semanal de novedades",
        "comprobacion": [
            {"nombre": "contenedores", "tipo": "docker", "proyecto": "boletin"},
        ]},
    "blog": {
        "nombre": "Blog", "grupo": "Webs",
        "comprobacion": [{"nombre": "web", "tipo": "http", "url": "https://blog.example.com/"}]},
    "documentacion": {
        "nombre": "Documentación", "grupo": "Webs",
        "comprobacion": [{"nombre": "web", "tipo": "http", "url": "https://docs.example.com/"}]},
    "proxy": {
        "nombre": "Proxy inverso", "grupo": "Infraestructura",
        "comprobacion": [{"nombre": "servicio", "tipo": "systemd", "unidad": "nginx.service"}]},
    "docker": {
        "nombre": "Docker", "grupo": "Infraestructura",
        "comprobacion": [{"nombre": "servicio", "tipo": "systemd", "unidad": "docker.service"}]},
    "copias": {
        "nombre": "Copias de seguridad", "grupo": "Infraestructura",
        "descripcion": "Copia nocturna cifrada fuera del servidor",
        "comprobacion": [{"nombre": "última copia", "tipo": "fichero",
                          "ruta": "/var/lib/copias/estado.json", "horas_maximas": 36,
                          "contiene": '"resultado": "ok"'},
                         {"nombre": "limpieza semanal", "tipo": "latido",
                          "clave": "demo-limpieza-semanal", "cada_minutos": 10080}]},
}

# Latencia típica (ms) de cada comprobación que mide latencia.
LATENCIAS = {"tienda/web": 120, "tienda/api": 65, "pagos/api": 90, "pagos/base de datos": 2,
             "blog/web": 180, "documentacion/web": 150}
# La documentación está caída ahora mismo, para ver cómo se muestra un incidente.
CAIDA_AHORA = "documentacion/web"
# Incidentes pasados: (clave, hace cuántos días, duración en minutos, detalle).
PASADOS = [
    ("pagos/api", 2.3, 25, "HTTP 503"),
    ("tienda/contenedores", 11.6, 70, "worker: exited (código 137)"),
    ("blog/web", 19.2, 12, "sin respuesta en 5 s"),
    ("pagos/base de datos", 33.5, 8, "conexión rechazada"),
    ("tienda/api", 58.1, 140, "HTTP 502"),
]
# Un corte de luz simulado: (hace cuántos días, duración en minutos).
APAGON = (2.6, 190)


def preparar() -> tuple[Rutas, Almacen, Callable]:
    base = Path(tempfile.mkdtemp(prefix="centinela-demo-"))
    rutas = Rutas(base / "config", base / "datos")
    rutas.preparar()
    escribir_atomico(rutas.general,
                     "[general]\nescuchar = \"127.0.0.1:8020\"\npanel_publico = true\n")
    for app_id, datos in APPS.items():
        guardar_app(rutas, app_id, datos)
    almacen = Almacen(":memory:")
    Autenticacion(rutas.datos, almacen).fijar_clave(CLAVE_DEMO)
    _historial(almacen)
    return rutas, almacen, _simular


def _claves() -> dict[str, list[str]]:
    return {app_id: [f"{app_id}/{c['nombre']}" for c in d["comprobacion"]]
            for app_id, d in APPS.items()}


def _historial(almacen: Almacen) -> None:
    aleatorio = random.Random(7)
    ahora = int(time.time())
    caidas = [(clave, ahora - int(dias * 86400), ahora - int(dias * 86400) + minutos * 60)
              for clave, dias, minutos, _ in PASADOS]
    inicio_caida_actual = ahora - 7 * 60
    apagado_desde = ahora - int(APAGON[0] * 86400)
    apagado_hasta = apagado_desde + APAGON[1] * 60

    def falla(clave: str, ts: int) -> bool:
        if clave == CAIDA_AHORA and ts >= inicio_caida_actual:
            return True
        return any(c == clave and ini <= ts < fin for c, ini, fin in caidas)

    # Cada 15 min hasta hace 7 días y cada 100 s después: menos filas, sin huecos que parezcan paradas.
    instantes = list(range(ahora - 90 * 86400, ahora - 7 * 86400, 900))
    instantes += list(range(ahora - 7 * 86400, ahora, 100))
    for ts in instantes:
        if apagado_desde <= ts < apagado_hasta:
            continue
        filas = []
        hora_del_dia = time.localtime(ts).tm_hour
        carga = 1.0 + 0.35 * (9 <= hora_del_dia <= 22)  # más lento en horas de uso
        for app_id, claves in _claves().items():
            oks = []
            for clave in claves:
                ok = not falla(clave, ts)
                ms = None
                if ok and clave in LATENCIAS:
                    ms = max(1, round(aleatorio.gauss(LATENCIAS[clave] * carga,
                                                      LATENCIAS[clave] * 0.15)))
                filas.append((clave, ok, ms, "" if ok else "fallo simulado"))
                oks.append(ok)
            filas.append((app_id, all(oks), None, ""))
        filas.append((GLOBAL, all(f[1] for f in filas), None, ""))
        almacen.registrar(ts, filas)

    for (clave, ini, fin), (_, _, _, detalle) in zip(caidas, PASADOS):
        almacen.abrir_incidente(clave, ini, detalle)
        almacen.cerrar_incidente(clave, fin)
    almacen.abrir_incidente(CAIDA_AHORA, inicio_caida_actual, "HTTP 502")
    almacen.registrar_arranque(apagado_hasta + 20, apagado_hasta - 40)


def _simular(tipo: str, opciones: dict, ctx: Contexto) -> Resultado:
    """Sustituye a las comprobaciones reales con resultados verosímiles."""
    clave = _POR_OBJETIVO[(tipo, TIPOS[tipo].objetivo(opciones))]
    if clave == CAIDA_AHORA:
        return Resultado(False, "HTTP 502", 0, {"Código": "502", "Servidor": "nginx"})
    base = LATENCIAS.get(clave, 3)
    ms = max(1, round(random.gauss(base, base * 0.15)))
    if tipo == "http":
        return Resultado(True, "HTTP 200", ms, {
            "Código": "200", "Servidor": "nginx",
            "Certificado": "caduca en 61 días", "Emisor": "Let's Encrypt"})
    if tipo == "docker":
        return Resultado(True, "3 contenedores en marcha", ms, {
            "app": "en marcha (healthy) · arrancado hace 6 días · ejemplo/app:1.4",
            "db": "en marcha (healthy) · arrancado hace 6 días · postgres:17",
            "worker": "en marcha · arrancado hace 2 días · ejemplo/app:1.4"})
    if tipo == "systemd":
        return Resultado(True, "unidad active", ms, {"Estado": "active (running)",
                                                       "Reinicios": "0"})
    if tipo == "fichero":
        return Resultado(True, "actualizado hace 7 h", ms, {
            "Modificado": time.strftime("%Y-%m-%d 04:12"), "resultado": "ok",
            "Copiado": "5,1 GB", "Nuevo": "38 MB", "Duración": "4 min"})
    if tipo == "latido":
        return Resultado(True, "último latido hace 2 días", ms, {
            "Último latido": time.strftime("%Y-%m-%d 05:30", time.localtime(time.time() - 2 * 86400))})
    return Resultado(True, "puerto abierto", ms)


def _por_objetivo() -> dict[tuple[str, str], str]:
    mapa = {}
    for app_id, datos in APPS.items():
        for c in interpretar_app(app_id, datos).comprobaciones:
            mapa[(c.tipo, TIPOS[c.tipo].objetivo(c.opciones))] = c.clave
    return mapa


_POR_OBJETIVO = _por_objetivo()
