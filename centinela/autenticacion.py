"""Clave de administración, sesiones y freno a los intentos.

La clave se guarda como hash scrypt en `<datos>/clave`. Cada sesión es un
valor al azar que va en una cookie; en la base de datos solo queda su huella,
así que «Salir» la cierra de verdad, y cambiar la clave las cierra todas.
También se puede entrar desde Timón, si comparten un secreto en `<datos>/timon`.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import threading
import time
from pathlib import Path

from .almacen import Almacen, Sesion
from .pases import Pases

DURACION_SESION = 30 * 86400
SIN_USO = 7 * 86400  # una sesión que nadie usa en este tiempo se cierra
MINIMO_CLAVE = 16
# Las claves de antes siguen valiendo: sus parámetros van guardados con ellas.
N, R, P = 2**16, 8, 1
MAX_FALLOS, VENTANA_FALLOS = 5, 15 * 60
# Cada comprobación ocupa 64 MB: de dos en dos, una avalancha de intentos no se queda con la memoria.
_PLAZAS = threading.BoundedSemaphore(2)
ESPERA_PLAZA = 5


class Saturado(Exception):
    """Hay demasiadas claves comprobándose a la vez."""


def _hash(clave: str, sal: bytes, n: int, r: int, p: int) -> bytes:
    if not _PLAZAS.acquire(timeout=ESPERA_PLAZA):
        raise Saturado
    try:
        return hashlib.scrypt(clave.encode(), salt=sal, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)
    finally:
        _PLAZAS.release()


def _huella(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def red(ip: str) -> str:
    """La red de quien llama: en IPv6 cada casa tiene millones de direcciones, así que se cuenta la /64."""
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return "desconocida"
    if direccion.version == 6:
        if direccion.ipv4_mapped:
            return str(direccion.ipv4_mapped)
        return str(ipaddress.ip_network((direccion, 64), strict=False))
    return str(direccion)


def _escribir_privado(ruta: Path, contenido: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(f".{ruta.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(contenido)
    os.replace(tmp, ruta)


class Autenticacion:
    def __init__(self, carpeta_datos: Path, almacen: Almacen):
        self._ruta_clave = carpeta_datos / "clave"
        self._ruta_secreto = carpeta_datos / "secreto"
        self._almacen = almacen
        self.pases = Pases(carpeta_datos / "timon")
        self._intentos: dict[str, list[float]] = {}
        self._cerrojo = threading.Lock()

    # --- clave -------------------------------------------------------------

    def hay_clave(self) -> bool:
        return self._ruta_clave.exists()

    def fijar_clave(self, clave: str) -> None:
        if len(clave) < MINIMO_CLAVE:
            raise ValueError(f"la clave debe tener al menos {MINIMO_CLAVE} caracteres "
                             "(cuatro palabras elegidas al azar valen)")
        if len(set(clave)) < 6:
            raise ValueError("la clave repite demasiado los mismos caracteres")
        sal = secrets.token_bytes(16)
        valor = _hash(clave, sal, N, R, P)
        _escribir_privado(self._ruta_clave, f"scrypt${N}${R}${P}${sal.hex()}${valor.hex()}\n")
        self.cerrar_sesiones()

    def quitar_clave(self) -> None:
        self._ruta_clave.unlink(missing_ok=True)
        self.cerrar_sesiones()

    def _leer_clave(self) -> tuple[str, bytes, bytes, tuple[int, int, int]] | None:
        try:
            texto = self._ruta_clave.read_text().strip()
            _, n, r, p, sal, valor = texto.split("$")
            return texto, bytes.fromhex(sal), bytes.fromhex(valor), (int(n), int(r), int(p))
        except (FileNotFoundError, ValueError):
            return None

    def comprobar_clave(self, clave: str) -> bool:
        guardada = self._leer_clave()
        if guardada is None:
            return False
        _, sal, valor, parametros = guardada
        return hmac.compare_digest(_hash(clave, sal, *parametros), valor)

    # --- freno a los intentos ------------------------------------------------

    def intentar(self, ip: str) -> bool:
        """Apunta un intento desde esa red; False si ya lleva demasiados.

        Se apunta antes de comprobar la clave: mandar muchos a la vez no da más
        oportunidades. Y cada red lleva su cuenta: nadie deja fuera a los demás.
        """
        ahora = time.monotonic()
        with self._cerrojo:
            self._intentos = {r: vivos for r, ts in self._intentos.items()
                              if (vivos := [t for t in ts if t > ahora - VENTANA_FALLOS])}
            anteriores = self._intentos.setdefault(red(ip), [])
            if len(anteriores) >= MAX_FALLOS:
                return False
            anteriores.append(ahora)
            return True

    def perdonar(self, ip: str) -> None:
        """Ha entrado: sus fallos de antes ya no cuentan."""
        with self._cerrojo:
            self._intentos.pop(red(ip), None)

    # --- sesiones ----------------------------------------------------------

    def _huella_clave(self) -> str:
        guardada = self._leer_clave()
        return _huella(guardada[0]) if guardada else ""

    def crear_sesion(self, ip: str = "", agente: str = "") -> str:
        valor = secrets.token_urlsafe(32)
        self._almacen.abrir_sesion(_huella(valor), self._huella_clave(), ip, agente, self._limites())
        return valor

    def sesion_valida(self, valor: str | None) -> bool:
        if not valor or not self.hay_clave():
            return False
        return self._almacen.usar_sesion(_huella(valor), self._huella_clave(), self._limites())

    def cerrar_sesion(self, valor: str | None) -> None:
        if valor:
            self._almacen.cerrar_sesiones(_huella(valor))

    def cerrar_sesiones(self) -> int:
        return self._almacen.cerrar_sesiones()

    def sesiones(self) -> list[Sesion]:
        return self._almacen.sesiones(self._huella_clave(), self._limites())

    @staticmethod
    def _limites() -> tuple[int, int]:
        """Una sesión creada, o usada por última vez, antes de esto ya no vale."""
        ahora = int(time.time())
        return ahora - DURACION_SESION, ahora - SIN_USO

    # --- formularios ---------------------------------------------------------

    def _secreto(self) -> bytes:
        try:
            return bytes.fromhex(self._ruta_secreto.read_text().strip())
        except (FileNotFoundError, ValueError):
            _escribir_privado(self._ruta_secreto, secrets.token_hex(32) + "\n")
            return bytes.fromhex(self._ruta_secreto.read_text().strip())

    def token_csrf(self, sesion: str) -> str:
        return hmac.new(self._secreto(), f"csrf|{sesion}".encode(), hashlib.sha256).hexdigest()

    def csrf_valido(self, sesion: str | None, token: str | None) -> bool:
        if not sesion or not token:
            return False
        return hmac.compare_digest(self.token_csrf(sesion), token)
