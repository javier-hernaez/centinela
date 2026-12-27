"""Pases de Timón: entrar en el panel desde Timón sin volver a escribir la clave.

Timón firma un pase (un JWT con HS256) que vale para una sola app, una sola vez
y durante un minuto. El secreto que comparten los dos está en `<datos>/timon`;
sin ese fichero no se acepta ninguno. Qué lleva un pase y por qué se comprueba
cada cosa: https://github.com/javier-hernaez/timon/blob/main/docs/pases.md
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import threading
import time
import urllib.parse
from pathlib import Path

log = logging.getLogger("centinela")

CABECERA = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"  # {"alg":"HS256","typ":"JWT"}
SECRETO_MINIMO = 32
ADELANTO, DURACION_MAXIMA = 30, 120  # segundos


class PaseNoValido(Exception):
    """El motivo va al registro; a quien lo trae solo se le dice que no vale."""


class Pases:
    def __init__(self, ruta_secreto: Path):
        self._ruta = ruta_secreto
        self._desde = int(time.time())  # de los firmados antes de arrancar no se sabe si ya se usaron
        self._usados: dict[str, int] = {}
        self._cerrojo = threading.Lock()

    def _secreto(self) -> bytes | None:
        try:
            secreto = self._ruta.read_bytes().strip()
        except FileNotFoundError:
            return None
        if len(secreto) < SECRETO_MINIMO:
            log.error("%s es demasiado corto: no se aceptan pases de Timón", self._ruta)
            return None
        return secreto

    @property
    def activos(self) -> bool:
        return self._secreto() is not None

    def comprobar(self, pase: str, anfitrion: str) -> None:
        """Gasta el pase si es bueno; si no, lanza PaseNoValido."""
        secreto = self._secreto()
        firmado, _, firma = pase.rpartition(".")
        if secreto is None or not hmac.compare_digest(_firma(secreto, firmado), firma.encode()):
            raise PaseNoValido("la firma no es buena")
        cabecera, _, cuerpo = firmado.partition(".")
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
        if cabecera != CABECERA or datos["iss"] != "timon":
            raise PaseNoValido("no es un pase de Timón")
        if urllib.parse.urlsplit(datos["aud"]).netloc != anfitrion.lower():
            raise PaseNoValido(f"es para {datos['aud']}")
        ahora = time.time()
        if not self._desde <= datos["iat"] <= ahora + ADELANTO \
                or not ahora < datos["exp"] <= datos["iat"] + DURACION_MAXIMA:
            raise PaseNoValido("ha caducado")
        with self._cerrojo:
            self._usados = {jti: exp for jti, exp in self._usados.items() if exp > ahora}
            if datos["jti"] in self._usados:
                raise PaseNoValido("ya se ha usado")
            self._usados[datos["jti"]] = datos["exp"]


def _firma(secreto: bytes, firmado: str) -> bytes:
    return base64.urlsafe_b64encode(hmac.digest(secreto, firmado.encode(), "sha256")).rstrip(b"=")
