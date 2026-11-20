"""Bucle de comprobaciones y estado agregado."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import comprobaciones
from .comprobaciones import Resultado
from .config import Comprobacion, Config, ErrorConfig, cargar

log = logging.getLogger("centinela")


@dataclass
class Seguimiento:
    """Historia reciente de una comprobación."""

    resultado: Resultado
    fallos_seguidos: int = 0
    en_fallo: bool = False
    desde: float = field(default_factory=time.time)  # último cambio ok ↔ fallo


class Monitor:
    def __init__(self, ruta_config: Path, ejecutar=comprobaciones.ejecutar):
        self.ruta_config = Path(ruta_config)
        self._ejecutar = ejecutar
        self._lock = threading.Lock()
        self._seguimiento: dict[str, Seguimiento] = {}
        self._mtime = self._leer_mtime()
        self.config: Config = cargar(self.ruta_config)  # si falla al arrancar, que falle
        self.aviso_config: str | None = None
        self.ultima_ronda: float | None = None

    # --- configuración ---------------------------------------------------

    def _leer_mtime(self) -> float | None:
        try:
            return self.ruta_config.stat().st_mtime
        except FileNotFoundError:
            return None

    def recargar_si_cambia(self) -> None:
        mtime = self._leer_mtime()
        if mtime == self._mtime:
            return
        self._mtime = mtime
        try:
            nueva = cargar(self.ruta_config)
        except ErrorConfig as e:
            # Se sigue vigilando con la configuración anterior: una errata al
            # editar el fichero no debe dejar todo sin vigilancia.
            self.aviso_config = f"configuración no aplicada: {e}"
            log.error("%s", self.aviso_config)
            return
        if (nueva.host, nueva.puerto) != (self.config.host, self.config.puerto):
            log.warning("«escuchar» ha cambiado: se aplicará al reiniciar el servicio")
        self.config = nueva
        self.aviso_config = None
        log.info("configuración recargada: %d comprobaciones activas",
                 len(nueva.comprobaciones_activas()))

    # --- rondas ----------------------------------------------------------

    def ronda(self) -> None:
        config = self.config
        activas = config.comprobaciones_activas()
        resultados: dict[str, Resultado] = {}
        if activas:
            with ThreadPoolExecutor(max_workers=min(16, len(activas))) as pool:
                futuros = {
                    c.clave: pool.submit(self._ejecutar, c, config.tiempo_maximo, config.docker)
                    for c in activas
                }
                resultados = {clave: f.result() for clave, f in futuros.items()}

        ahora = time.time()
        with self._lock:
            # Lo que ya no está activo deja de tener historial: al reactivarlo
            # empieza de cero.
            self._seguimiento = {
                k: v for k, v in self._seguimiento.items() if k in resultados
            }
            for c in activas:
                self._actualizar(c, resultados[c.clave], config.fallos_para_alerta, ahora)
            self.ultima_ronda = ahora

    def _actualizar(self, c: Comprobacion, r: Resultado, umbral: int, ahora: float) -> None:
        s = self._seguimiento.get(c.clave)
        if s is None:
            s = self._seguimiento[c.clave] = Seguimiento(r, desde=ahora)
        s.resultado = r
        s.fallos_seguidos = 0 if r.ok else s.fallos_seguidos + 1
        en_fallo = s.fallos_seguidos >= umbral
        if en_fallo != s.en_fallo:
            s.en_fallo = en_fallo
            s.desde = ahora
            if en_fallo:
                log.warning("%s: FALLO (%s)", c.clave, r.detalle)
            else:
                log.info("%s: recuperada (%s)", c.clave, r.detalle)

    def bucle(self, parar: threading.Event) -> None:
        while not parar.is_set():
            inicio = time.monotonic()
            try:
                self.recargar_si_cambia()
                self.ronda()
            except Exception:
                log.exception("error inesperado en la ronda de comprobaciones")
            espera = self.config.intervalo - (time.monotonic() - inicio)
            parar.wait(max(1.0, espera))

    # --- estado ----------------------------------------------------------

    def instantanea(self) -> dict:
        """Estado listo para publicar. `estado` es «ok» o «fallo»."""
        config = self.config
        ahora = time.time()
        with self._lock:
            seguimiento = dict(self._seguimiento)
            ultima = self.ultima_ronda

        apps = []
        fallan = []
        for app in config.apps:
            if not app.activa:
                apps.append({"nombre": app.nombre, "estado": "desactivada", "comprobaciones": []})
                continue
            lista = []
            for c in app.comprobaciones:
                s = seguimiento.get(c.clave)
                if s is None:
                    lista.append({"nombre": c.nombre, "tipo": c.tipo, "estado": "pendiente"})
                    continue
                if s.en_fallo:
                    fallan.append(c.clave)
                lista.append({
                    "nombre": c.nombre,
                    "tipo": c.tipo,
                    "estado": "fallo" if s.en_fallo else "ok",
                    "detalle": s.resultado.detalle,
                    "ms": s.resultado.ms,
                    "fallos_seguidos": s.fallos_seguidos,
                    "desde": _iso(s.desde),
                })
            lista += [{"nombre": n, "estado": "desactivada"} for n in app.desactivadas]
            estados = {x["estado"] for x in lista}
            estado_app = "fallo" if "fallo" in estados else (
                "pendiente" if "pendiente" in estados else "ok")
            apps.append({"nombre": app.nombre, "estado": estado_app, "comprobaciones": lista})

        avisos = []
        if self.aviso_config:
            avisos.append(self.aviso_config)
        # Si el bucle se ha quedado colgado, los resultados guardados ya no
        # dicen nada: mejor avisar fuera que dar un «ok» antiguo.
        caducado = ultima is None or ahora - ultima > max(3 * config.intervalo, 90)
        if caducado:
            avisos.append("el monitor no completa rondas de comprobación")

        return {
            "estado": "fallo" if fallan or caducado else "ok",
            "fallan": fallan,
            "ultima_ronda": _iso(ultima) if ultima else None,
            "avisos": avisos,
            "apps": apps,
        }


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).astimezone().isoformat(timespec="seconds")
