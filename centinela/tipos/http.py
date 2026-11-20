"""Comprobación HTTP(S): la página responde con el código esperado."""

from __future__ import annotations

import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo

LIMITE_CUERPO = 256 * 1024
# El certificado cambia muy poco: se consulta como mucho una vez cada hora.
CADUCIDAD_CACHE_TLS = 3600
DIAS_AVISO_TLS = 14

_cache_tls: dict[tuple[str, int], tuple[float, datetime | None, str]] = {}
_cerrojo_tls = threading.Lock()


def _validar(o: dict) -> None:
    partes = urllib.parse.urlsplit(o["url"])
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErrorValidacion("«url» debe empezar por http:// o https://")


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    peticion = urllib.request.Request(o["url"], headers={"User-Agent": "centinela"})
    contexto = None
    if o.get("verificar_tls", True) is False:
        # Solo si quien configura lo pide (`verificar_tls = false`), p. ej. un
        # servicio interno con certificado autofirmado.
        contexto = ssl._create_unverified_context()  # nosemgrep: python.lang.security.unverified-ssl-context.unverified-ssl-context
    inicio = time.monotonic()
    try:
        respuesta = urllib.request.urlopen(peticion, timeout=ctx.tiempo_maximo, context=contexto)
    except urllib.error.HTTPError as e:
        respuesta = e
    with respuesta:
        codigo = respuesta.status
        cuerpo = respuesta.read(LIMITE_CUERPO) if "contiene" in o else b""
        servidor = respuesta.headers.get("Server", "")
        url_final = respuesta.geturl()
    ms = round((time.monotonic() - inicio) * 1000)

    datos = {"Código": str(codigo)}
    if servidor:
        datos["Servidor"] = servidor[:60]
    if url_final != o["url"]:
        datos["Redirige a"] = url_final
    partes = urllib.parse.urlsplit(o["url"])
    if partes.scheme == "https" and o.get("verificar_tls", True):
        datos.update(_datos_certificado(partes.hostname, partes.port or 443, ctx.tiempo_maximo))

    if not _codigo_esperado(codigo, o.get("estado_esperado")):
        return Resultado(False, f"HTTP {codigo}", ms, datos)
    if "contiene" in o and o["contiene"].encode() not in cuerpo:
        return Resultado(False, f"HTTP {codigo}, falta el texto esperado", ms, datos)
    return Resultado(True, f"HTTP {codigo}", ms, datos)


def _codigo_esperado(codigo: int, esperado) -> bool:
    if esperado is None or esperado == []:
        return 200 <= codigo < 400
    return codigo in esperado


def _datos_certificado(host: str, puerto: int, tiempo_maximo: float) -> dict[str, str]:
    clave = (host, puerto)
    ahora = time.time()
    with _cerrojo_tls:
        guardado = _cache_tls.get(clave)
    if guardado is None or ahora - guardado[0] > CADUCIDAD_CACHE_TLS:
        try:
            caduca, emisor = _leer_certificado(host, puerto, tiempo_maximo)
        except (OSError, ValueError):
            caduca, emisor = None, ""
        guardado = (ahora, caduca, emisor)
        with _cerrojo_tls:
            _cache_tls[clave] = guardado
    _, caduca, emisor = guardado
    if caduca is None:
        return {}
    dias = (caduca - datetime.now(timezone.utc)).days
    datos = {"Certificado": f"caduca en {dias} días ({caduca:%Y-%m-%d})"}
    if dias < DIAS_AVISO_TLS:
        datos["Certificado"] += " ⚠"
    if emisor:
        datos["Emisor"] = emisor
    return datos


def _leer_certificado(host: str, puerto: int, tiempo_maximo: float):
    contexto = ssl.create_default_context()
    with socket.create_connection((host, puerto), timeout=tiempo_maximo) as s:
        with contexto.wrap_socket(s, server_hostname=host) as tls:
            cert = tls.getpeercert()
    caduca = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), timezone.utc)
    emisor = dict(x[0] for x in cert.get("issuer", ())).get("organizationName", "")
    return caduca, emisor


TIPO = Tipo(
    nombre="http",
    titulo="Página web (HTTP)",
    descripcion="La URL responde con un código 2xx/3xx, o con el que indiques.",
    campos=(
        Campo("url", "URL", obligatorio=True, ayuda="Ejemplo: https://ejemplo.com/salud"),
        Campo("estado_esperado", "Códigos esperados", "lista_enteros",
              ayuda="Vacío: cualquier 2xx o 3xx. Ejemplo: 200, 401"),
        Campo("contiene", "Texto que debe aparecer", ayuda="Opcional"),
        Campo("verificar_tls", "Verificar el certificado TLS", "booleano", defecto=True),
    ),
    comprobar=_comprobar,
    mide_latencia=True,
    validar=_validar,
    objetivo=lambda o: o["url"],
)
