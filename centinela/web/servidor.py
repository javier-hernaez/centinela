"""Servidor HTTP del panel y del endpoint `/estado`.

Pensado para escuchar en 127.0.0.1 detrás de un túnel o un proxy que pone el
HTTPS. Lo que llega sin las cabeceras de un proxy viene del propio equipo.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import urllib.parse
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..autenticacion import Autenticacion, Saturado
from ..monitor import Monitor
from . import vistas
from .respuesta import Respuesta, redirigir
from .rutas import PREFIJO_LATIDO, RUTA_PASE, RUTAS, SIEMPRE_ABIERTAS
from .vistas import Vista

log = logging.getLogger("centinela")

COOKIE = "centinela"
LIMITE_FORMULARIO = 64 * 1024
MAX_CONEXIONES = 100  # cada una es un hilo
CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; manifest-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
CABECERAS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}
HSTS = "max-age=31536000"
# Las pone el túnel o el proxy: si no hay ninguna, la petición es del propio equipo.
DE_UN_PROXY = ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For", "X-Forwarded-Proto", "Forwarded")


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._plazas = threading.BoundedSemaphore(MAX_CONEXIONES)

    def process_request(self, request, client_address):
        if not self._plazas.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._plazas.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._plazas.release()


def crear_servidor(monitor: Monitor, auth: Autenticacion, host: str, puerto: int) -> Servidor:
    class Manejador(BaseHTTPRequestHandler):
        server_version = "centinela"
        sys_version = ""
        timeout = 30  # que una conexión lenta no retenga un hilo para siempre

        def do_GET(self):
            self._atender("GET", con_cuerpo=True)

        def do_HEAD(self):
            self._atender("GET", con_cuerpo=False)

        def do_POST(self):
            self._atender("POST", con_cuerpo=True)

        def log_message(self, formato, *args):
            log.debug("%s %s", self.address_string(), formato % args)

        # --- peticiones -------------------------------------------------

        def _atender(self, metodo: str, con_cuerpo: bool):
            partes = urllib.parse.urlsplit(self.path)
            self.ruta = partes.path
            self.consulta = urllib.parse.parse_qs(partes.query)
            self.formulario: dict[str, list[str]] = {}
            if not self._anfitrion_conocido():
                self._enviar(Respuesta(421, "Centinela no responde a ese nombre. Si entras por un túnel o un proxy, "
                                            "añádelo a «dominios» en centinela.toml.\n",
                                       tipo="text/plain; charset=utf-8"), con_cuerpo)
                return
            self.sesion = self._leer_cookie()
            self.admin = auth.sesion_valida(self.sesion)
            self.vista = Vista(monitor, self.admin,
                               auth.token_csrf(self.sesion) if self.admin else "",
                               auth.hay_clave())
            try:
                self._encaminar(metodo)
            except Respuesta as r:
                self._enviar(r, con_cuerpo)
            except Saturado:
                self._enviar(Respuesta(503, vistas.entrar(self.vista, "Hay demasiadas entradas a la vez. Prueba otra vez "
                                                                      "en un momento.", self.pide_timon())), con_cuerpo)
            except Exception:
                log.exception("error al atender %s %s", metodo, self.ruta)
                self._enviar(Respuesta(500, vistas.error(self.vista, 500, "Error interno")),
                             con_cuerpo)

        def _encaminar(self, metodo: str):
            abierta = self.ruta in SIEMPRE_ABIERTAS or self.ruta.startswith(PREFIJO_LATIDO)
            if not abierta and not self.admin \
                    and not monitor.config.general.panel_publico:
                raise redirigir("/entrar")
            for metodo_ruta, patron, funcion, requiere_admin in RUTAS:
                m = patron.fullmatch(self.ruta)
                if metodo_ruta != metodo or not m:
                    continue
                argumentos = [None if g is None else urllib.parse.unquote(g) for g in m.groups()]
                if metodo == "POST":
                    self.formulario = self._leer_formulario()
                if requiere_admin:
                    self._exigir_admin(metodo)
                funcion(self, *argumentos)
                return
            if any(p.fullmatch(self.ruta) for _, p, _, _ in RUTAS):
                raise Respuesta(405, vistas.error(self.vista, 405, "Método no permitido"))
            raise Respuesta(404, vistas.error(self.vista, 404, "No existe esta página"))

        def _exigir_admin(self, metodo: str):
            if not self.admin:
                if metodo == "GET":
                    raise redirigir("/entrar")
                raise Respuesta(403, vistas.error(self.vista, 403, "Tienes que entrar primero"))
            if metodo == "POST" and not auth.csrf_valido(self.sesion, self.campo("csrf")):
                raise Respuesta(403, vistas.error(
                    self.vista, 403, "El formulario ha caducado; vuelve a intentarlo"))

        def _anfitrion_conocido(self) -> bool:
            """Que una web no pueda llegar al panel apuntando su propio dominio a 127.0.0.1 (DNS rebinding).

            Eso solo se puede hacer con un nombre, nunca con una dirección IP. Lo que llega por un proxy
            se comprueba si se ha dicho en `dominios` por cuáles se entra.
            """
            try:
                nombre = urllib.parse.urlsplit("//" + self.headers.get("Host", "").strip()).hostname or ""
            except ValueError:
                return False
            dominios = monitor.config.general.dominios
            if nombre in dominios:
                return True
            if not self.es_local():
                return not dominios
            try:
                ipaddress.ip_address(nombre)
                return True
            except ValueError:
                return nombre == "localhost"

        def _leer_cookie(self) -> str | None:
            try:
                galleta = SimpleCookie(self.headers.get("Cookie", ""))
            except CookieError:
                return None
            nombre = self.nombre_cookie()
            return galleta[nombre].value if nombre in galleta else None

        def _leer_formulario(self) -> dict[str, list[str]]:
            # Además del token CSRF, se rechaza cualquier POST que venga de otra web
            # (menos el de Timón, que trae su propia firma).
            origen = self.headers.get("Origin")
            if self.ruta != RUTA_PASE:
                ajeno = bool(origen) and urllib.parse.urlsplit(origen).netloc != self.headers.get("Host")
                if ajeno or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
                    raise Respuesta(403, vistas.error(self.vista, 403, "Origen no permitido"))
            try:
                longitud = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                longitud = -1
            if not 0 <= longitud <= LIMITE_FORMULARIO:
                raise Respuesta(413, vistas.error(self.vista, 413, "Formulario demasiado grande"))
            cuerpo = self.rfile.read(longitud).decode("utf-8", "replace")
            return urllib.parse.parse_qs(cuerpo, keep_blank_values=True)

        def campo(self, nombre: str) -> str | None:
            valores = self.formulario.get(nombre)
            return valores[0] if valores else None

        # --- quién llama ---------------------------------------------------

        def es_https(self) -> bool:
            return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

        def nombre_cookie(self) -> str:
            # Con este prefijo, ninguna otra web del mismo dominio puede ponerla ni cambiarla.
            return f"__Host-{COOKIE}" if self.es_https() else COOKIE

        def _desde_el_equipo(self) -> bool:
            try:
                return ipaddress.ip_address(self.client_address[0]).is_loopback
            except ValueError:
                return False

        def es_local(self) -> bool:
            return self._desde_el_equipo() and not any(self.headers.get(c) for c in DE_UN_PROXY)

        def ip(self) -> str:
            """La dirección de quien llama. Las cabeceras solo se creen si las pone un proxy de este equipo."""
            direccion = self.client_address[0]
            if self._desde_el_equipo():
                # De X-Forwarded-For, la última la añade el proxy; las anteriores las puede inventar quien llama.
                direccion = (self.headers.get("CF-Connecting-IP") or self.headers.get("X-Real-IP")
                             or self.headers.get("X-Forwarded-For", "").split(",")[-1] or direccion).strip()
            try:
                return str(ipaddress.ip_address(direccion))
            except ValueError:
                return "desconocida"

        def agente(self) -> str:
            return "".join(c for c in self.headers.get("User-Agent", "") if c.isprintable())[:200]

        def pide_timon(self) -> bool:
            """Desde fuera de este equipo, la clave no vale: se entra con un pase de Timón."""
            return not monitor.config.general.clave_desde_fuera and not self.es_local()

        # --- respuesta -------------------------------------------------------

        def _enviar(self, r: Respuesta, con_cuerpo: bool):
            cuerpo = r.cuerpo.encode() if isinstance(r.cuerpo, str) else r.cuerpo
            self.send_response(r.codigo)
            self.send_header("Content-Type", r.tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            for k, valor in CABECERAS.items():
                self.send_header(k, valor)
            if self.es_https():
                self.send_header("Strict-Transport-Security", HSTS)
            if r.tipo.startswith("text/html"):
                self.send_header("Content-Security-Policy", CSP)
            if "Cache-Control" not in r.cabeceras:
                self.send_header("Cache-Control", "no-store")
            for k, valor in r.cabeceras.items():
                self.send_header(k, valor)
            self.end_headers()
            if con_cuerpo:
                self.wfile.write(cuerpo)

    servidor = Servidor((host, puerto), Manejador)
    servidor.auth = auth
    return servidor
