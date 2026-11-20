"""Ejecución de cada tipo de comprobación.

Los mensajes de detalle se publican en el endpoint, así que se redactan
sin direcciones internas ni trazas: solo qué ha fallado.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import Comprobacion

LIMITE_CUERPO = 256 * 1024


@dataclass(frozen=True)
class Resultado:
    ok: bool
    detalle: str
    ms: int = 0


def ejecutar(c: Comprobacion, tiempo_maximo: float, socket_docker: str) -> Resultado:
    inicio = time.monotonic()
    try:
        if c.tipo == "http":
            ok, detalle = _http(c.opciones, tiempo_maximo)
        elif c.tipo == "tcp":
            ok, detalle = _tcp(c.opciones, tiempo_maximo)
        elif c.tipo == "systemd":
            ok, detalle = _systemd(c.opciones, tiempo_maximo)
        elif c.tipo == "docker":
            ok, detalle = _docker(c.opciones, tiempo_maximo, socket_docker)
        else:
            ok, detalle = False, f"tipo desconocido «{c.tipo}»"
    except Exception as e:  # cualquier fallo de la comprobación es un fallo de la app
        ok, detalle = False, describir_error(e, tiempo_maximo)
    return Resultado(ok, detalle, round((time.monotonic() - inicio) * 1000))


def describir_error(e: BaseException, tiempo_maximo: float) -> str:
    if isinstance(e, urllib.error.URLError) and not isinstance(e, urllib.error.HTTPError):
        e = e.reason if isinstance(e.reason, BaseException) else e
    if isinstance(e, (TimeoutError, socket.timeout, subprocess.TimeoutExpired)):
        return f"sin respuesta en {tiempo_maximo:g} s"
    if isinstance(e, ConnectionRefusedError):
        return "conexión rechazada"
    if isinstance(e, ConnectionResetError):
        return "conexión cortada"
    if isinstance(e, socket.gaierror):
        return "no se resuelve el nombre"
    if isinstance(e, ssl.SSLCertVerificationError):
        return "certificado TLS no válido"
    if isinstance(e, ssl.SSLError):
        return "error TLS"
    if isinstance(e, FileNotFoundError):
        return "no encontrado"
    if isinstance(e, PermissionError):
        return "permiso denegado"
    if isinstance(e, OSError) and e.strerror:
        return e.strerror.lower()
    return type(e).__name__


# --- HTTP -----------------------------------------------------------------

def _http(o: dict, tiempo_maximo: float) -> tuple[bool, str]:
    peticion = urllib.request.Request(o["url"], headers={"User-Agent": "centinela"})
    contexto = None
    if o.get("verificar_tls", True) is False:
        contexto = ssl._create_unverified_context()  # nosec: opción explícita del usuario
    try:
        respuesta = urllib.request.urlopen(peticion, timeout=tiempo_maximo, context=contexto)
    except urllib.error.HTTPError as e:
        respuesta = e
    with respuesta:
        codigo = respuesta.status
        cuerpo = respuesta.read(LIMITE_CUERPO) if "contiene" in o else b""

    if not _codigo_esperado(codigo, o.get("estado_esperado")):
        return False, f"HTTP {codigo}"
    if "contiene" in o and str(o["contiene"]).encode() not in cuerpo:
        return False, f"HTTP {codigo}, falta el texto esperado"
    return True, f"HTTP {codigo}"


def _codigo_esperado(codigo: int, esperado) -> bool:
    if esperado is None:
        return 200 <= codigo < 400
    if isinstance(esperado, list):
        return codigo in esperado
    return codigo == esperado


# --- TCP ------------------------------------------------------------------

def _tcp(o: dict, tiempo_maximo: float) -> tuple[bool, str]:
    with socket.create_connection((o["host"], o["puerto"]), timeout=tiempo_maximo):
        return True, "puerto abierto"


# --- systemd --------------------------------------------------------------

def _systemd(o: dict, tiempo_maximo: float) -> tuple[bool, str]:
    orden = ["systemctl"]
    if o.get("usuario", False):
        orden.append("--user")
    orden += ["is-active", "--", o["unidad"]]
    salida = subprocess.run(orden, capture_output=True, text=True, timeout=tiempo_maximo)
    estado = salida.stdout.strip() or "desconocida"
    return estado == "active", f"unidad {estado}"


# --- Docker ---------------------------------------------------------------

class _ConexionUnix(http.client.HTTPConnection):
    def __init__(self, ruta: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._ruta = ruta

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self._ruta)
        except OSError:
            s.close()
            raise
        self.sock = s


class ErrorDocker(Exception):
    pass


def docker_get(ruta_socket: str, ruta: str, tiempo_maximo: float):
    """GET a la API de Docker. Devuelve el JSON, o None si responde 404."""
    conexion = _ConexionUnix(ruta_socket, tiempo_maximo)
    try:
        conexion.request("GET", ruta)
        r = conexion.getresponse()
        cuerpo = r.read()
    finally:
        conexion.close()
    if r.status == 404:
        return None
    if r.status != 200:
        raise ErrorDocker(f"la API de Docker respondió {r.status}")
    return json.loads(cuerpo)


def evaluar_contenedor(info: dict) -> tuple[bool, str]:
    """Decide si un contenedor está bien a partir de su `docker inspect`."""
    estado = info.get("State", {})
    if estado.get("Restarting"):
        return False, "reiniciándose en bucle"
    if estado.get("Status") != "running":
        codigo = estado.get("ExitCode")
        extra = f" (código {codigo})" if estado.get("Status") == "exited" else ""
        return False, f"{estado.get('Status', 'desconocido')}{extra}"
    salud = (estado.get("Health") or {}).get("Status")
    if salud is None:
        return True, "en marcha"
    if salud == "healthy":
        return True, "en marcha (healthy)"
    if salud == "starting":
        return False, "arrancando"
    return False, f"en marcha pero {salud}"


def _docker(o: dict, tiempo_maximo: float, ruta_socket: str) -> tuple[bool, str]:
    if "contenedor" in o:
        nombre = urllib.parse.quote(o["contenedor"], safe="")
        info = docker_get(ruta_socket, f"/containers/{nombre}/json", tiempo_maximo)
        if info is None:
            return False, "el contenedor no existe"
        return evaluar_contenedor(info)

    proyecto = o["proyecto"]
    filtro = json.dumps({"label": [f"com.docker.compose.project={proyecto}"]})
    lista = docker_get(
        ruta_socket,
        "/containers/json?all=true&filters=" + urllib.parse.quote(filtro),
        tiempo_maximo,
    )
    ignorar = set(o.get("ignorar", []))
    servicios = []
    for resumen in lista or []:
        etiquetas = resumen.get("Labels") or {}
        servicio = etiquetas.get("com.docker.compose.service", resumen["Id"][:12])
        # Los `docker compose run` sueltos no forman parte del despliegue.
        if etiquetas.get("com.docker.compose.oneoff") == "True" or servicio in ignorar:
            continue
        info = docker_get(ruta_socket, f"/containers/{resumen['Id']}/json", tiempo_maximo)
        if info is None:  # desapareció entre las dos llamadas
            continue
        servicios.append((servicio, *evaluar_contenedor(info)))

    if not servicios:
        return False, "no hay contenedores del proyecto"
    malos = [f"{s}: {d}" for s, ok, d in sorted(servicios) if not ok]
    if malos:
        return False, "; ".join(malos)
    n = len(servicios)
    return True, "1 contenedor en marcha" if n == 1 else f"{n} contenedores en marcha"
