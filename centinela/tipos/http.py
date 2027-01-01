"""Comprobación HTTP(S): la página responde con el código esperado.

Opcionalmente mira más cosas de la misma respuesta: un texto, un valor de su JSON, lo que ha tardado,
los días que le quedan al certificado o una fecha del JSON que no debería ser demasiado antigua. Esto
último sirve para saber que algo que debería actualizarse solo (una dependencia, una sincronización)
lleva tiempo parado.
"""

from __future__ import annotations

import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone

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
    if ("campo_fecha" in o) != ("max_dias" in o):
        raise ErrorValidacion("«campo_fecha» y «max_dias» van juntos")
    if o.get("max_dias", 1) < 1:
        raise ErrorValidacion("«max_dias» tiene que ser 1 o más")
    if ("campo_json" in o) != ("valor_json" in o):
        raise ErrorValidacion("«campo_json» y «valor_json» van juntos")
    if o.get("latencia_maxima", 1) < 1:
        raise ErrorValidacion("«latencia_maxima» tiene que ser 1 o más")
    if "dias_certificado" in o:
        if o["dias_certificado"] < 1:
            raise ErrorValidacion("«dias_certificado» tiene que ser 1 o más")
        if partes.scheme != "https" or o.get("verificar_tls", True) is False:
            raise ErrorValidacion("«dias_certificado» necesita una URL https:// y verificar el certificado")


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    peticion = urllib.request.Request(o["url"], headers={"User-Agent": "centinela"})
    contexto = None
    if o.get("verificar_tls", True) is False:
        # `verificar_tls = false`, para certificados autofirmados.
        contexto = ssl._create_unverified_context()  # nosemgrep: python.lang.security.unverified-ssl-context.unverified-ssl-context
    inicio = time.monotonic()
    try:
        respuesta = urllib.request.urlopen(peticion, timeout=ctx.tiempo_maximo, context=contexto)
    except urllib.error.HTTPError as e:
        respuesta = e
    with respuesta:
        codigo = respuesta.status
        lee_cuerpo = any(k in o for k in ("contiene", "campo_fecha", "campo_json"))
        cuerpo = _leer_cuerpo(respuesta, ctx.tiempo_maximo) if lee_cuerpo else b""
        servidor = respuesta.headers.get("Server", "")
        url_final = respuesta.geturl()
    ms = round((time.monotonic() - inicio) * 1000)

    datos = {"Código": str(codigo)}
    if servidor:
        datos["Servidor"] = servidor[:60]
    if url_final != o["url"]:
        datos["Redirige a"] = url_final
    partes = urllib.parse.urlsplit(o["url"])
    dias_certificado = None
    if partes.scheme == "https" and o.get("verificar_tls", True):
        dias_certificado, del_certificado = _datos_certificado(
            partes.hostname, partes.port or 443, ctx.tiempo_maximo)
        datos.update(del_certificado)

    if not _codigo_esperado(codigo, o.get("estado_esperado")):
        return Resultado(False, f"HTTP {codigo}", ms, datos)
    if "contiene" in o and o["contiene"].encode() not in cuerpo:
        return Resultado(False, f"HTTP {codigo}, falta el texto esperado", ms, datos)
    if "campo_json" in o:
        valor = _como_texto(_valor_json(cuerpo, o["campo_json"]))
        datos[f"«{o['campo_json']}»"] = "no está" if valor is None else valor[:80]
        if valor != o["valor_json"]:
            return Resultado(False, f"HTTP {codigo}, «{o['campo_json']}» no vale lo esperado", ms, datos)
    if dias_certificado is not None and dias_certificado < o.get("dias_certificado", 0):
        return Resultado(False, f"el certificado caduca en {dias_certificado} días", ms, datos)
    if ms > o.get("latencia_maxima", ms):
        return Resultado(False, f"HTTP {codigo}, lenta: {ms} ms (máximo {o['latencia_maxima']})", ms, datos)
    if "campo_fecha" in o:
        return _comprobar_fecha(o["campo_fecha"], o["max_dias"], cuerpo, codigo, ms, datos)
    return Resultado(True, f"HTTP {codigo}", ms, datos)


def _leer_cuerpo(respuesta, tiempo_maximo: float) -> bytes:
    """Lee el cuerpo con un plazo para el total.

    El del socket es por lectura: una respuesta que llega a cuentagotas no lo
    agota nunca y dejaría colgada la ronda entera, con todas las demás apps.
    """
    limite = time.monotonic() + tiempo_maximo
    cuerpo = b""
    while len(cuerpo) < LIMITE_CUERPO:
        trozo = respuesta.read1(LIMITE_CUERPO - len(cuerpo))
        if not trozo:
            break
        cuerpo += trozo
        if time.monotonic() > limite:
            raise TimeoutError
    return cuerpo


def _comprobar_fecha(campo: str, max_dias: int, cuerpo: bytes, codigo: int, ms: int,
                     datos: dict[str, str]) -> Resultado:
    valor = _valor_json(cuerpo, campo)
    fecha = _leer_fecha(valor)
    if fecha is None:
        return Resultado(False, f"HTTP {codigo}, sin fecha en «{campo}»", ms, datos)
    dias = (datetime.now(timezone.utc).date() - fecha).days
    datos[f"«{campo}»"] = f"{valor} (hace {dias} días)"
    if dias < -1:  # un día puede ser la zona horaria
        return Resultado(False, f"«{campo}» tiene una fecha del futuro", ms, datos)
    if dias > max_dias:
        return Resultado(False, f"«{campo}» de hace {dias} días (máximo {max_dias})", ms, datos)
    return Resultado(True, f"HTTP {codigo}", ms, datos)


def _valor_json(cuerpo: bytes, campo: str):
    """`campo` admite rutas con puntos para objetos y listas: «version.fecha», «servicios.0.estado»."""
    try:
        valor = json.loads(cuerpo)
    except ValueError:
        return None
    for parte in campo.split("."):
        if isinstance(valor, dict):
            valor = valor.get(parte)
        elif isinstance(valor, list) and parte.isdecimal() and int(parte) < len(valor):
            valor = valor[int(parte)]
        else:
            return None
    return valor


def _como_texto(valor) -> str | None:
    """Un valor simple del JSON tal como se escribe en la configuración."""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    return str(valor) if isinstance(valor, (str, int, float)) else None


def _leer_fecha(valor) -> date | None:
    """Fecha ISO (2026-10-26, con o sin hora) o versión por fecha (2026.10.26, 2026.10.26.1)."""
    if not isinstance(valor, str):
        return None
    m = re.match(r"(\d{4})[.-](\d{1,2})[.-](\d{1,2})", valor.strip())
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _codigo_esperado(codigo: int, esperado) -> bool:
    if esperado is None or esperado == []:
        return 200 <= codigo < 400
    return codigo in esperado


def _datos_certificado(host: str, puerto: int, tiempo_maximo: float) -> tuple[int | None, dict[str, str]]:
    """Días que le quedan (None si no se ha podido leer) y lo que se enseña en el panel."""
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
        return None, {}
    dias = (caduca - datetime.now(timezone.utc)).days
    datos = {"Certificado": f"caduca en {dias} días ({caduca:%Y-%m-%d})"}
    if dias < DIAS_AVISO_TLS:
        datos["Certificado"] += " ⚠"
    if emisor:
        datos["Emisor"] = emisor
    return dias, datos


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
        Campo("campo_fecha", "Campo JSON con una fecha",
              ayuda="Opcional. Ejemplo: version.fecha. Vale una fecha ISO o una versión como 2026.10.26"),
        Campo("max_dias", "Antigüedad máxima de esa fecha (días)", "entero",
              ayuda="Junto con el campo anterior: falla si la fecha es más antigua"),
        Campo("campo_json", "Campo JSON que comprobar",
              ayuda="Opcional. Ejemplo: estado, o servicios.0.estado"),
        Campo("valor_json", "Valor que debe tener ese campo", ayuda="Ejemplo: ok, true, 3"),
        Campo("latencia_maxima", "Respuesta más lenta admitida (ms)", "entero",
              ayuda="Opcional. Falla si tarda más, aunque responda bien"),
        Campo("dias_certificado", "Avisar si al certificado le quedan menos de (días)", "entero",
              ayuda="Opcional. Ejemplo: 14"),
    ),
    comprobar=_comprobar,
    mide_latencia=True,
    validar=_validar,
    objetivo=lambda o: o["url"],
)
