"""Lectura y validación del fichero de configuración (TOML)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ErrorConfig(Exception):
    """El fichero de configuración no existe o no es válido."""


# Claves admitidas por cada tipo de comprobación (además de las comunes).
# Rechazar claves desconocidas evita que una errata («activo» en vez de
# «activa») pase desapercibida y deje una comprobación mal configurada.
CLAVES_COMUNES = {"tipo", "nombre", "activa"}
CLAVES_POR_TIPO = {
    "http": {"url", "estado_esperado", "contiene", "verificar_tls"},
    "tcp": {"host", "puerto"},
    "docker": {"contenedor", "proyecto", "ignorar"},
    "systemd": {"unidad", "usuario"},
}
OBLIGATORIAS_POR_TIPO = {
    "http": {"url"},
    "tcp": {"host", "puerto"},
    "docker": set(),
    "systemd": {"unidad"},
}
CLAVES_GENERAL = {"escuchar", "intervalo", "fallos_para_alerta", "tiempo_maximo", "docker"}
CLAVES_APP = {"nombre", "activa", "comprobacion"}


@dataclass(frozen=True)
class Comprobacion:
    app: str
    nombre: str
    tipo: str
    opciones: dict = field(hash=False, compare=False)

    @property
    def clave(self) -> str:
        return f"{self.app}/{self.nombre}"


@dataclass(frozen=True)
class App:
    nombre: str
    activa: bool
    comprobaciones: tuple[Comprobacion, ...]
    # Comprobaciones con `activa = false` dentro de una app activa.
    desactivadas: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    puerto: int = 8020
    intervalo: float = 30.0
    fallos_para_alerta: int = 2
    tiempo_maximo: float = 5.0
    docker: str = "/var/run/docker.sock"
    apps: tuple[App, ...] = ()

    def comprobaciones_activas(self) -> list[Comprobacion]:
        return [c for app in self.apps if app.activa for c in app.comprobaciones]


def cargar(ruta: Path) -> Config:
    try:
        with open(ruta, "rb") as f:
            datos = tomllib.load(f)
    except FileNotFoundError as e:
        raise ErrorConfig(f"no existe {ruta}") from e
    except tomllib.TOMLDecodeError as e:
        raise ErrorConfig(f"{ruta}: TOML no válido: {e}") from e
    return interpretar(datos)


def interpretar(datos: dict) -> Config:
    general = datos.get("general", {})
    _sin_claves_extra(general, CLAVES_GENERAL, "[general]")
    _sin_claves_extra(datos, {"general", "app"}, "el nivel superior")

    host, puerto = _direccion(general.get("escuchar", "127.0.0.1:8020"))
    intervalo = _numero(general, "intervalo", 30, minimo=5)
    fallos = int(_numero(general, "fallos_para_alerta", 2, minimo=1))
    tiempo = _numero(general, "tiempo_maximo", 5, minimo=0.5)
    if tiempo >= intervalo:
        raise ErrorConfig("[general] tiempo_maximo debe ser menor que intervalo")

    apps = []
    nombres_app = set()
    for i, bruto in enumerate(datos.get("app", []), start=1):
        sitio = f"[[app]] n.º {i}"
        if not isinstance(bruto, dict):
            raise ErrorConfig(f"{sitio}: debe ser una tabla")
        _sin_claves_extra(bruto, CLAVES_APP, sitio)
        nombre = bruto.get("nombre")
        if not isinstance(nombre, str) or not nombre.strip():
            raise ErrorConfig(f"{sitio}: falta «nombre»")
        nombre = nombre.strip()
        if nombre in nombres_app:
            raise ErrorConfig(f"app «{nombre}» repetida")
        nombres_app.add(nombre)
        apps.append(_app(nombre, bruto, f"app «{nombre}»"))

    return Config(
        host=host,
        puerto=puerto,
        intervalo=intervalo,
        fallos_para_alerta=fallos,
        tiempo_maximo=tiempo,
        docker=str(general.get("docker", "/var/run/docker.sock")),
        apps=tuple(apps),
    )


def _app(nombre: str, bruto: dict, sitio: str) -> App:
    activa = _booleano(bruto, "activa", True, sitio)
    comprobaciones = []
    desactivadas = []
    usados: dict[str, int] = {}
    lista = bruto.get("comprobacion", [])
    if not lista:
        raise ErrorConfig(f"{sitio}: no tiene ninguna [[app.comprobacion]]")
    for j, c in enumerate(lista, start=1):
        sitio_c = f"{sitio}, comprobación n.º {j}"
        if not isinstance(c, dict):
            raise ErrorConfig(f"{sitio_c}: debe ser una tabla")
        tipo = c.get("tipo")
        if tipo not in CLAVES_POR_TIPO:
            validos = ", ".join(sorted(CLAVES_POR_TIPO))
            raise ErrorConfig(f"{sitio_c}: «tipo» debe ser uno de: {validos}")
        _sin_claves_extra(c, CLAVES_COMUNES | CLAVES_POR_TIPO[tipo], sitio_c)
        faltan = OBLIGATORIAS_POR_TIPO[tipo] - c.keys()
        if faltan:
            raise ErrorConfig(f"{sitio_c}: falta {', '.join(sorted(faltan))}")
        if tipo == "docker" and ("contenedor" in c) == ("proyecto" in c):
            raise ErrorConfig(f"{sitio_c}: indica «contenedor» o «proyecto» (uno de los dos)")
        if tipo == "tcp" and not isinstance(c["puerto"], int):
            raise ErrorConfig(f"{sitio_c}: «puerto» debe ser un número")

        nombre_c = c.get("nombre")
        if nombre_c is None:
            n = usados.get(tipo, 0) + 1
            usados[tipo] = n
            nombre_c = tipo if n == 1 else f"{tipo}-{n}"
        if any(x.nombre == nombre_c for x in comprobaciones) or nombre_c in desactivadas:
            raise ErrorConfig(f"{sitio}: comprobación «{nombre_c}» repetida")

        opciones = {k: v for k, v in c.items() if k not in CLAVES_COMUNES}
        if _booleano(c, "activa", True, sitio_c):
            comprobaciones.append(Comprobacion(nombre, nombre_c, tipo, opciones))
        else:
            desactivadas.append(nombre_c)
    return App(nombre, activa, tuple(comprobaciones), tuple(desactivadas))


def _sin_claves_extra(tabla: dict, permitidas: set[str], sitio: str) -> None:
    extra = set(tabla) - permitidas
    if extra:
        raise ErrorConfig(f"{sitio}: clave desconocida {', '.join(sorted(extra))}")


def _booleano(tabla: dict, clave: str, defecto: bool, sitio: str) -> bool:
    valor = tabla.get(clave, defecto)
    if not isinstance(valor, bool):
        raise ErrorConfig(f"{sitio}: «{clave}» debe ser true o false")
    return valor


def _numero(tabla: dict, clave: str, defecto: float, minimo: float) -> float:
    valor = tabla.get(clave, defecto)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or valor < minimo:
        raise ErrorConfig(f"[general] «{clave}» debe ser un número ≥ {minimo}")
    return float(valor)


def _direccion(texto: str) -> tuple[str, int]:
    host, sep, puerto = str(texto).rpartition(":")
    if not sep or not puerto.isdigit():
        raise ErrorConfig("[general] «escuchar» debe tener la forma host:puerto")
    return host or "127.0.0.1", int(puerto)
