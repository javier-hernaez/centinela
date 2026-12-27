"""Clave de administración y sesiones.

La clave se guarda como hash scrypt en `<datos>/clave`. La sesión es una
cookie firmada con HMAC (secreto aleatorio en `<datos>/secreto`) que incluye
una huella del hash: cambiar la clave cierra todas las sesiones abiertas.
También se puede entrar desde Timón, si comparten un secreto en `<datos>/timon`.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from pathlib import Path

from .pases import Pases

DURACION_SESION = 30 * 86400
N, R, P = 2**14, 8, 1
MAX_FALLOS, VENTANA_FALLOS = 10, 15 * 60


def _hash(clave: str, sal: bytes, n: int = N, r: int = R, p: int = P) -> bytes:
    return hashlib.scrypt(clave.encode(), salt=sal, n=n, r=r, p=p, dklen=32)


def _escribir_privado(ruta: Path, contenido: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(f".{ruta.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(contenido)
    os.replace(tmp, ruta)


class Autenticacion:
    def __init__(self, carpeta_datos: Path):
        self._ruta_clave = carpeta_datos / "clave"
        self._ruta_secreto = carpeta_datos / "secreto"
        self.pases = Pases(carpeta_datos / "timon")
        self._fallos: list[float] = []
        self._cerrojo = threading.Lock()

    # --- clave -------------------------------------------------------------

    def hay_clave(self) -> bool:
        return self._ruta_clave.exists()

    def fijar_clave(self, clave: str) -> None:
        if len(clave) < 10:
            raise ValueError("la clave debe tener al menos 10 caracteres")
        sal = secrets.token_bytes(16)
        _escribir_privado(self._ruta_clave,
                          f"scrypt${N}${R}${P}${sal.hex()}${_hash(clave, sal).hex()}\n")

    def quitar_clave(self) -> None:
        self._ruta_clave.unlink(missing_ok=True)

    def _leer_clave(self) -> tuple[str, bytes, bytes, tuple[int, int, int]] | None:
        try:
            texto = self._ruta_clave.read_text().strip()
            _, n, r, p, sal, valor = texto.split("$")
            return texto, bytes.fromhex(sal), bytes.fromhex(valor), (int(n), int(r), int(p))
        except (FileNotFoundError, ValueError):
            return None

    def demasiados_intentos(self) -> bool:
        with self._cerrojo:
            limite = time.monotonic() - VENTANA_FALLOS
            self._fallos = [t for t in self._fallos if t > limite]
            return len(self._fallos) >= MAX_FALLOS

    def comprobar_clave(self, clave: str) -> bool:
        guardada = self._leer_clave()
        if guardada is None:
            return False
        _, sal, valor, (n, r, p) = guardada
        ok = hmac.compare_digest(_hash(clave, sal, n, r, p), valor)
        if not ok:
            with self._cerrojo:
                self._fallos.append(time.monotonic())
        return ok

    # --- sesiones ----------------------------------------------------------

    def _secreto(self) -> bytes:
        try:
            return bytes.fromhex(self._ruta_secreto.read_text().strip())
        except (FileNotFoundError, ValueError):
            _escribir_privado(self._ruta_secreto, secrets.token_hex(32) + "\n")
            return bytes.fromhex(self._ruta_secreto.read_text().strip())

    def _firma(self, datos: str) -> str:
        guardada = self._leer_clave()
        huella = guardada[0] if guardada else ""
        return hmac.new(self._secreto(), f"{datos}|{huella}".encode(), hashlib.sha256).hexdigest()

    def crear_sesion(self) -> str:
        expira = int(time.time()) + DURACION_SESION
        aleatorio = secrets.token_hex(8)
        datos = f"{expira}.{aleatorio}"
        return f"{datos}.{self._firma(datos)}"

    def sesion_valida(self, valor: str | None) -> bool:
        if not valor or not self.hay_clave():
            return False
        expira, _, resto = valor.partition(".")
        aleatorio, _, firma = resto.partition(".")
        if not expira.isdigit() or int(expira) < time.time():
            return False
        return hmac.compare_digest(self._firma(f"{expira}.{aleatorio}"), firma)

    def token_csrf(self, sesion: str) -> str:
        return hmac.new(self._secreto(), f"csrf|{sesion}".encode(), hashlib.sha256).hexdigest()

    def csrf_valido(self, sesion: str | None, token: str | None) -> bool:
        if not sesion or not token:
            return False
        return hmac.compare_digest(self.token_csrf(sesion), token)
