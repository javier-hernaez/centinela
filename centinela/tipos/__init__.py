"""Tipos de comprobación.

Cada módulo de este paquete define un tipo: sus campos (con los que se valida
la configuración y se genera el formulario de la web) y la función que lo
comprueba. Para añadir un tipo nuevo basta con crear un módulo con una
variable `TIPO` y añadir su nombre a `MODULOS`.
"""

from __future__ import annotations

import importlib
import socket
import ssl
import subprocess
import time
import urllib.error
from dataclasses import dataclass, field
from typing import Any, Callable


# Con lo que empieza el detalle de lo que acierta y falla sin parar.
A_RATOS = "falla a ratos: "


def ventana_a_ratos(umbral: int) -> tuple[int, int]:
    """Cuántos resultados se miran para ver si falla a ratos, y cuántos fallos son demasiados.

    Lo que acierta y falla sin parar no llega nunca a los fallos seguidos que abren
    un incidente. Con un umbral de 2 cuenta como caída si falla 5 de las últimas 10
    veces, y se da por arreglado tras 5 aciertos seguidos.
    """
    return 5 * umbral, 2 * umbral + 1


class ErrorValidacion(Exception):
    """Opciones de una comprobación que no tienen sentido."""


@dataclass(frozen=True)
class Resultado:
    ok: bool
    # Resumen corto y publicable: sin direcciones internas ni trazas.
    detalle: str
    ms: int = 0
    # Información adicional para quien administra el panel (etiqueta → valor).
    datos: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Latido:
    ts: int
    ok: bool
    mensaje: str = ""


@dataclass(frozen=True)
class Contexto:
    tiempo_maximo: float
    socket_docker: str
    # Último latido recibido con una clave (por su huella; ver tipos/latido.py).
    latido: Callable[[str], Latido | None] | None = None
    # Desde cuándo se espera el primero, para no esperarlo eternamente.
    latido_desde: Callable[[str], int | None] | None = None


@dataclass(frozen=True)
class Campo:
    nombre: str
    etiqueta: str
    # texto | entero | booleano | lista_enteros | lista_texto
    clase: str = "texto"
    obligatorio: bool = False
    ayuda: str = ""
    defecto: Any = None
    # Valor propuesto al crear una comprobación desde la web (p. ej. una clave al azar).
    generar: Callable[[], str] | None = None

    def convertir(self, valor: Any) -> Any:
        """Valida un valor leído del TOML (ya tipado)."""
        ok = {
            "texto": lambda v: isinstance(v, str),
            "entero": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "booleano": lambda v: isinstance(v, bool),
            "lista_enteros": lambda v: isinstance(v, list) and all(
                isinstance(x, int) and not isinstance(x, bool) for x in v),
            "lista_texto": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
        }[self.clase](valor)
        if not ok:
            raise ErrorValidacion(f"«{self.nombre}» no tiene el formato esperado ({self.clase})")
        if self.clase == "texto" and self.obligatorio and not valor.strip():
            raise ErrorValidacion(f"«{self.nombre}» no puede estar vacío")
        return valor

    def desde_formulario(self, texto: str | None) -> Any:
        """Convierte lo escrito en un formulario. None si se deja vacío."""
        if self.clase == "booleano":
            return texto is not None
        texto = (texto or "").strip()
        if not texto:
            return None
        try:
            if self.clase == "entero":
                return int(texto)
            if self.clase == "lista_enteros":
                return [int(x) for x in texto.replace(",", " ").split()]
            if self.clase == "lista_texto":
                return [x.strip() for x in texto.split(",") if x.strip()]
        except ValueError as e:
            raise ErrorValidacion(f"«{self.etiqueta}» debe ser un número") from e
        return texto

    def a_formulario(self, valor: Any) -> str:
        if valor is None:
            return ""
        if isinstance(valor, list):
            return ", ".join(str(x) for x in valor)
        return str(valor)


@dataclass(frozen=True)
class Tipo:
    nombre: str
    titulo: str
    descripcion: str
    campos: tuple[Campo, ...]
    comprobar: Callable[[dict, Contexto], Resultado]
    # Si el tiempo de respuesta dice algo de la app (HTTP, TCP) y merece gráfica.
    mide_latencia: bool = False
    # Comprobaciones adicionales entre campos.
    validar: Callable[[dict], None] = lambda opciones: None
    # Qué se vigila, en una frase (solo se enseña a quien administra).
    objetivo: Callable[[dict], str] = lambda opciones: ""

    def campo(self, nombre: str) -> Campo | None:
        return next((c for c in self.campos if c.nombre == nombre), None)

    def validar_opciones(self, opciones: dict) -> dict:
        conocidos = {c.nombre for c in self.campos}
        extra = set(opciones) - conocidos
        if extra:
            raise ErrorValidacion(f"clave desconocida {', '.join(sorted(extra))}")
        limpias = {}
        for c in self.campos:
            if c.nombre in opciones:
                limpias[c.nombre] = c.convertir(opciones[c.nombre])
            elif c.obligatorio:
                raise ErrorValidacion(f"falta «{c.nombre}»")
        self.validar(limpias)
        return limpias


MODULOS = ("http", "tcp", "docker", "systemd", "fichero", "latido")


def _cargar() -> dict[str, Tipo]:
    tipos = {}
    for nombre in MODULOS:
        modulo = importlib.import_module(f"{__name__}.{nombre}")
        tipo: Tipo = modulo.TIPO
        tipos[tipo.nombre] = tipo
    return tipos


TIPOS: dict[str, Tipo] = _cargar()


def ejecutar(tipo: str, opciones: dict, ctx: Contexto) -> Resultado:
    """Ejecuta una comprobación sin dejar escapar excepciones."""
    inicio = time.monotonic()
    try:
        r = TIPOS[tipo].comprobar(opciones, ctx)
    except Exception as e:  # cualquier fallo de la comprobación es un fallo de la app
        r = Resultado(False, describir_error(e, ctx.tiempo_maximo))
    if not r.ms:
        r = Resultado(r.ok, r.detalle, round((time.monotonic() - inicio) * 1000), r.datos)
    return r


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
