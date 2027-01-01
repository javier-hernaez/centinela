"""Bucle de comprobaciones, estado actual e incidentes."""

from __future__ import annotations

import hmac
import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable

from . import tipos
from .almacen import GLOBAL, Almacen
from .avisos import Avisador, Cambio
from .config import App, Comprobacion, Config, ErrorConfig, Rutas, cargar
from .tipos import A_RATOS, Contexto, Latido, Resultado, ventana_a_ratos
from .tipos.latido import huella

log = logging.getLogger("centinela")


@dataclass
class Seguimiento:
    """Historia reciente de una comprobación."""

    resultado: Resultado
    fallos_seguidos: int = 0
    en_fallo: bool = False
    desde: float = 0.0          # último cambio entre «ok» y «fallo»
    primer_fallo: float = 0.0   # inicio de la racha de fallos actual
    comprobado: float = 0.0
    # Falla, pero es de esperar y no cuenta como caída: «arrancando» (el servidor
    # se acaba de encender) o «mantenimiento». Vacío si no es el caso.
    espera: str = ""
    # Últimos resultados y si está en fallo por fallar a ratos.
    recientes: deque[bool] = field(default_factory=deque)
    a_ratos: bool = False
    ultimo_error: str = ""


class Monitor:
    def __init__(self, rutas: Rutas, almacen: Almacen, ejecutar=tipos.ejecutar,
                 arranque: Callable[[], float | None] | None = None,
                 avisador: Avisador | None = None):
        """`arranque` dice cuándo se encendió el servidor (ver `sistema.arranque`).

        Sin él no hay periodo de gracia tras encender el servidor, ni se
        registra el arranque para explicar los huecos del historial.
        """
        self.rutas = rutas
        self.almacen = almacen
        self._ejecutar = ejecutar
        self._arranque = arranque
        self.avisador = avisador or Avisador()
        self._cambios: list[Cambio] = []
        self.iniciado = time.time()
        self.duracion_ronda: float | None = None
        self._cerrojo = threading.Lock()
        self._despertar = threading.Event()
        self._firma = self._firma_config()
        self.config: Config = cargar(rutas)  # si el general está mal al arrancar, que falle
        self.aviso_general: str | None = None
        self.ultima_ronda: float | None = None
        self._ultima_purga = 0.0
        self._seguimiento: dict[str, Seguimiento] = {}
        self._recuperar_incidentes()
        self._avisar_errores(self.config)
        if arranque is not None:
            servidor = arranque()
            self.almacen.registrar_arranque(int(self.iniciado),
                                            None if servidor is None else int(servidor))

    # --- configuración -----------------------------------------------------

    def _firma_config(self) -> tuple:
        ficheros = [self.rutas.general, *sorted(self.rutas.apps.glob("*.toml"))]
        firma = []
        for f in ficheros:
            try:
                st = f.stat()
                firma.append((f.name, st.st_mtime_ns, st.st_size))
            except FileNotFoundError:
                pass
        return tuple(firma)

    def recargar(self, forzar: bool = False) -> None:
        firma = self._firma_config()
        if firma == self._firma and not forzar:
            return
        self._firma = firma
        anterior = self.config
        try:
            nueva = cargar(self.rutas)
            self.aviso_general = None
        except ErrorConfig as e:
            # Con una errata en centinela.toml se siguen usando los ajustes anteriores.
            self.aviso_general = f"centinela.toml no aplicado: {e}"
            log.error("%s", self.aviso_general)
            return
        # Una app con el fichero roto se sigue vigilando con su versión anterior.
        conservadas = [a for a in anterior.apps
                       if f"{a.id}.toml" in nueva.errores and nueva.app(a.id) is None]
        if conservadas:
            apps = tuple(sorted((*nueva.apps, *conservadas), key=lambda a: a.nombre.lower()))
            nueva = replace(nueva, apps=apps)
        g_ant, g_nue = anterior.general, nueva.general
        if (g_ant.host, g_ant.puerto) != (g_nue.host, g_nue.puerto):
            log.warning("«escuchar» ha cambiado: se aplicará al reiniciar el servicio")
        self.config = nueva
        self._avisar_errores(nueva)
        log.info("configuración recargada: %d apps, %d comprobaciones vigiladas",
                 len(nueva.apps), len(nueva.vigiladas()))

    @staticmethod
    def _avisar_errores(config: Config) -> None:
        for fichero, motivo in config.errores.items():
            log.error("apps/%s no aplicado: %s", fichero, motivo)

    def avisos(self) -> list[str]:
        avisos = [f"apps/{f} no aplicado: {m}" for f, m in self.config.errores.items()]
        if self.aviso_general:
            avisos.insert(0, self.aviso_general)
        if self.avisador.error:
            avisos.append(self.avisador.error)
        return avisos

    def despertar(self) -> None:
        """Adelanta la siguiente ronda (p. ej. tras añadir una app desde la web)."""
        self._despertar.set()

    # --- incidentes --------------------------------------------------------

    def _recuperar_incidentes(self) -> None:
        # Los incidentes abiertos sobreviven a un reinicio.
        umbral = self.config.general.fallos_para_alerta
        for clave, inc in self.almacen.incidentes_abiertos().items():
            self._seguimiento[clave] = Seguimiento(
                Resultado(False, inc.detalle), fallos_seguidos=umbral, en_fallo=True,
                desde=inc.inicio, primer_fallo=inc.inicio,
                a_ratos=inc.detalle.startswith(A_RATOS), ultimo_error=inc.detalle.removeprefix(A_RATOS))

    # --- rondas ------------------------------------------------------------

    def arranque_servidor(self) -> float | None:
        return self._arranque() if self._arranque else None

    def en_gracia(self, ahora: float | None = None) -> bool:
        """El servidor se acaba de encender y los servicios aún pueden estar arrancando."""
        arranque = self.arranque_servidor()
        ahora = time.time() if ahora is None else ahora
        return arranque is not None and ahora - arranque < self.config.general.gracia_arranque

    # --- mantenimiento y latidos -------------------------------------------

    def pausar(self, app_id: str, segundos: int) -> None:
        """Mantenimiento a mano: lo que falle en la app no cuenta hasta que acabe."""
        self.almacen.pausar(app_id, int(time.time()) + segundos)

    def reanudar(self, app_id: str) -> None:
        self.almacen.reanudar(app_id)

    def en_mantenimiento(self, app: App, ahora: float | None = None) -> bool:
        ahora = time.time() if ahora is None else ahora
        momento = datetime.fromtimestamp(ahora)
        ventanas = (*self.config.general.mantenimiento, *app.mantenimiento)
        return any(v.activa(momento) for v in ventanas) or app.id in self.almacen.pausas(int(ahora))

    def latido(self, clave: str, ok: bool, mensaje: str = "") -> bool:
        """Anota el aviso de una tarea. False si ninguna comprobación tiene esa clave."""
        conocidas = [c.opciones["clave"] for c in self.config.vigiladas() if c.tipo == "latido"]
        # Se comparan todas y en tiempo constante: la respuesta no da pistas de la clave.
        if not any([hmac.compare_digest(x.encode(), clave.encode()) for x in conocidas]):
            return False
        self.almacen.registrar_latido(huella(clave), Latido(int(time.time()), ok, mensaje[:200]))
        return True

    # --- una ronda ---------------------------------------------------------

    def ronda(self) -> None:
        inicio = time.monotonic()
        config = self.config
        g = config.general
        vigiladas = config.vigiladas()
        self.almacen.esperar_latidos(
            {huella(c.opciones["clave"]) for c in vigiladas if c.tipo == "latido"}, int(time.time()))
        ctx = Contexto(g.tiempo_maximo, g.docker, self.almacen.latido, self.almacen.latido_desde)
        resultados: dict[str, Resultado] = {}
        if vigiladas:
            with ThreadPoolExecutor(max_workers=min(16, len(vigiladas))) as pool:
                futuros = {c.clave: pool.submit(self._ejecutar, c.tipo, c.opciones, ctx)
                           for c in vigiladas}
                resultados = {clave: f.result() for clave, f in futuros.items()}

        ahora = time.time()
        ts = int(ahora)
        gracia = self.en_gracia(ahora)
        # Lo que falla mientras el servidor arranca o durante un mantenimiento no cuenta como caída.
        espera = {}
        for app in config.apps:
            motivo = "arrancando" if gracia else "mantenimiento" if self.en_mantenimiento(app, ahora) else ""
            espera.update((c.clave, motivo) for c in app.vigiladas)
        cuentan = {k: r for k, r in resultados.items() if r.ok or not espera[k]}
        filas: list[tuple[str, bool, int | None, str]] = []
        for c in vigiladas:
            r = cuentan.get(c.clave)
            if r is None:
                continue
            ms = r.ms if r.ok and tipos.TIPOS[c.tipo].mide_latencia else None
            filas.append((c.clave, r.ok, ms, r.detalle))
        for app in config.apps:
            propias = [cuentan[c.clave].ok for c in app.vigiladas if c.clave in cuentan]
            if propias:
                filas.append((app.id, all(propias), None, ""))
        if cuentan:
            filas.append((GLOBAL, all(r.ok for r in cuentan.values()), None, ""))
        self.almacen.registrar(ts, filas)

        with self._cerrojo:
            for c in vigiladas:
                self._actualizar(c, resultados[c.clave], g.fallos_para_alerta, ahora, espera[c.clave])
            # Lo borrado o desactivado cierra su incidente y empieza de cero si vuelve.
            for clave in set(self._seguimiento) - set(resultados):
                if self._seguimiento.pop(clave).en_fallo:
                    self.almacen.cerrar_incidente(clave, ts)
            self.ultima_ronda = ahora
            self.duracion_ronda = time.monotonic() - inicio
            cambios, self._cambios = self._cambios, []
        self.avisador.avisar(g.avisos, cambios)

        if ahora - self._ultima_purga > 3600:
            self.almacen.purgar(ts)
            self._ultima_purga = ahora

    def _actualizar(self, c: Comprobacion, r: Resultado, umbral: int, ahora: float,
                    espera: str = "") -> None:
        s = self._seguimiento.get(c.clave)
        if s is None:
            # «Funciona desde» cuenta desde el último incidente, no desde el reinicio.
            desde = self.almacen.funciona_desde(c.clave) if r.ok else None
            s = self._seguimiento[c.clave] = Seguimiento(r, desde=desde or ahora)
        s.resultado = r
        s.comprobado = ahora
        if espera and not r.ok and not s.en_fallo:
            if s.espera != espera:
                s.espera, s.desde = espera, ahora
            s.fallos_seguidos = 0
            s.recientes.clear()
            return
        if s.espera:
            # Ya responde (o se acabó el margen): se empieza a contar desde aquí.
            s.espera, s.desde = "", ahora
        if r.ok:
            s.fallos_seguidos = 0
        else:
            if s.fallos_seguidos == 0:
                s.primer_fallo = ahora
            s.fallos_seguidos += 1
            s.ultimo_error = r.detalle
        s.recientes.append(r.ok)
        s.a_ratos = self._falla_a_ratos(s, umbral)
        en_fallo = s.fallos_seguidos >= umbral
        if s.a_ratos and not en_fallo:
            en_fallo = True
            r = s.resultado = replace(r, ok=False, detalle=A_RATOS + s.ultimo_error)
        if en_fallo == s.en_fallo:
            return
        s.en_fallo = en_fallo
        s.desde = s.primer_fallo if en_fallo else ahora
        if en_fallo:
            log.warning("%s: FALLO (%s)", c.etiqueta, r.detalle)
            self.almacen.abrir_incidente(c.clave, int(s.primer_fallo), r.detalle)
        else:
            log.info("%s: recuperada (%s)", c.etiqueta, r.detalle)
            self.almacen.cerrar_incidente(c.clave, int(ahora))
        self._cambios.append(Cambio(c.etiqueta, en_fallo, r.detalle, s.desde))

    @staticmethod
    def _falla_a_ratos(s: Seguimiento, umbral: int) -> bool:
        """Si acierta y falla sin parar. Una caída normal se cierra con el primer acierto."""
        cuantos, demasiados = ventana_a_ratos(umbral)
        while len(s.recientes) > cuantos:
            s.recientes.popleft()
        if s.a_ratos:
            return len(s.recientes) < demasiados or not all(list(s.recientes)[-demasiados:])
        if s.en_fallo:
            if s.fallos_seguidos < umbral:
                s.recientes.clear()
            return False
        return s.recientes.count(False) >= demasiados

    def bucle(self, parar: threading.Event) -> None:
        while not parar.is_set():
            inicio = time.monotonic()
            try:
                self.recargar()
                self.ronda()
            except Exception:
                log.exception("error inesperado en la ronda de comprobaciones")
            espera = self.config.general.intervalo - (time.monotonic() - inicio)
            self._despertar.wait(max(1.0, espera))
            self._despertar.clear()

    # --- estado ------------------------------------------------------------

    def seguimiento(self, clave: str) -> Seguimiento | None:
        with self._cerrojo:
            return self._seguimiento.get(clave)

    def caducado(self) -> bool:
        """El bucle no completa rondas: los resultados guardados ya no valen."""
        intervalo = self.config.general.intervalo
        return self.ultima_ronda is None or time.time() - self.ultima_ronda > max(3 * intervalo, 90)

    def estado_comprobacion(self, c: Comprobacion, app_activa: bool = True) -> str:
        if not app_activa or not c.activa:
            return "desactivada"
        s = self.seguimiento(c.clave)
        if s is None or not s.comprobado:
            return "pendiente"
        if s.espera:
            return s.espera
        return "fallo" if s.en_fallo else "ok"

    def estado_app(self, app) -> str:
        if not app.activa:
            return "desactivada"
        estados = {self.estado_comprobacion(c) for c in app.vigiladas}
        if not estados:
            return "vacia"
        for estado in ("fallo", "arrancando", "mantenimiento", "pendiente"):
            if estado in estados:
                return estado
        return "ok"

    def instantanea(self) -> dict:
        """Estado listo para publicar en /estado. `estado` es «ok» o «fallo»."""
        config = self.config
        apps, fallan = [], []
        for app in config.apps:
            lista = []
            for c in app.comprobaciones:
                estado = self.estado_comprobacion(c, app.activa)
                s = self.seguimiento(c.clave)
                if estado in ("desactivada", "pendiente") or s is None:
                    if app.activa:
                        lista.append({"nombre": c.nombre, "tipo": c.tipo, "estado": estado})
                    continue
                if estado == "fallo":
                    fallan.append(c.etiqueta)
                lista.append({
                    "nombre": c.nombre,
                    "tipo": c.tipo,
                    "estado": estado,
                    "detalle": s.resultado.detalle,
                    "ms": s.resultado.ms,
                    "fallos_seguidos": s.fallos_seguidos,
                    "desde": iso(s.desde),
                })
            apps.append({"id": app.id, "nombre": app.nombre, "grupo": app.grupo,
                         "estado": self.estado_app(app), "comprobaciones": lista})

        avisos = self.avisos()
        caducado = self.caducado()
        if caducado:
            avisos.append("el monitor no completa rondas de comprobación")
        return {
            "estado": "fallo" if fallan or caducado else "ok",
            "fallan": fallan,
            "ultima_ronda": iso(self.ultima_ronda) if self.ultima_ronda else None,
            "avisos": avisos,
            "apps": apps,
        }


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).astimezone().isoformat(timespec="seconds")
