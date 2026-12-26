"""Avisos fuera del panel: un POST a la dirección que se configure.

Está apagado mientras no haya una dirección en `[avisos]`. Cada ronda manda
como mucho un aviso, con todo lo que ha caído y lo que se ha recuperado: si
se cae Docker, llega un mensaje y no veinte. Se envía desde su propio hilo,
para que un servicio lento no retrase las comprobaciones.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

log = logging.getLogger("centinela")

# Segundos de espera antes de cada reintento.
ESPERAS = (5, 30, 120)
PENDIENTES_MAXIMOS = 100


@dataclass(frozen=True)
class Destino:
    url: str
    formato: str = "json"       # json | texto
    autorizacion: str = ""      # valor de la cabecera Authorization


@dataclass(frozen=True)
class Cambio:
    """Una comprobación que ha caído o se ha recuperado."""

    etiqueta: str
    caida: bool
    detalle: str
    desde: float


def redactar(cambios: list[Cambio]) -> str:
    lineas = [f"Caída: {c.etiqueta} ({c.detalle})" for c in cambios if c.caida]
    lineas += [f"Recuperada: {c.etiqueta}" for c in cambios if not c.caida]
    return "\n".join(lineas)


def peticion(destino: Destino, cambios: list[Cambio]) -> urllib.request.Request:
    texto = redactar(cambios)
    cabeceras = {"User-Agent": "centinela"}
    if destino.autorizacion:
        cabeceras["Authorization"] = destino.autorizacion
    if destino.formato == "texto":
        cuerpo = texto.encode()
        cabeceras["Content-Type"] = "text/plain; charset=utf-8"
        # ntfy usa la cabecera Title como título de la notificación.
        cabeceras["Title"] = "Centinela"
    else:
        cuerpo = json.dumps({
            "estado": "fallo" if any(c.caida for c in cambios) else "ok",
            "texto": texto,
            "cambios": [{"comprobacion": c.etiqueta,
                         "estado": "fallo" if c.caida else "ok",
                         "detalle": c.detalle,
                         "desde": datetime.fromtimestamp(c.desde).astimezone()
                         .isoformat(timespec="seconds")} for c in cambios],
        }, ensure_ascii=False).encode()
        cabeceras["Content-Type"] = "application/json; charset=utf-8"
    return urllib.request.Request(destino.url, data=cuerpo, headers=cabeceras, method="POST")


def enviar(destino: Destino, cambios: list[Cambio], tiempo_maximo: float = 10) -> None:
    """Un intento. Lanza la excepción de urllib si no sale bien."""
    with urllib.request.urlopen(peticion(destino, cambios), timeout=tiempo_maximo):
        pass


class Avisador:
    def __init__(self, enviar: Callable[[Destino, list[Cambio]], None] = enviar,
                 esperas: tuple[float, ...] = ESPERAS):
        self._enviar = enviar
        self._esperas = esperas
        self._cola: queue.Queue = queue.Queue(PENDIENTES_MAXIMOS)
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()
        # Por qué no salió el último aviso; se enseña en el panel hasta que salga otro.
        self.error: str | None = None

    def avisar(self, destino: Destino | None, cambios: list[Cambio]) -> None:
        if destino is None:
            self.error = None
            return
        if not cambios:
            return
        try:
            self._cola.put_nowait((destino, cambios))
        except queue.Full:
            log.error("hay demasiados avisos sin enviar: se descarta el último")
            return
        if self._hilo is None:
            self._hilo = threading.Thread(target=self._trabajar, name="avisos", daemon=True)
            self._hilo.start()

    def _trabajar(self) -> None:
        while not self._parar.is_set():
            destino, cambios = self._cola.get()
            try:
                self._intentar(destino, cambios)
            finally:
                self._cola.task_done()

    def _intentar(self, destino: Destino, cambios: list[Cambio]) -> None:
        for espera in (*self._esperas, None):
            try:
                self._enviar(destino, cambios)
                self.error = None
                return
            except Exception as e:
                # Sin la dirección: puede llevar una clave dentro.
                motivo = f"HTTP {e.code}" if hasattr(e, "code") else type(e).__name__
                if espera is None:
                    self.error = f"el último aviso no se pudo enviar ({motivo})"
                    log.error("%s", self.error)
                elif self._parar.wait(espera):
                    return

    def esperar(self) -> None:
        """Hasta que no quede nada por enviar (para las pruebas)."""
        self._cola.join()
