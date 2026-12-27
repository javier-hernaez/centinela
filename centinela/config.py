"""Configuración: ajustes generales y una app por fichero.

    <config>/centinela.toml      ajustes generales
    <config>/apps/<id>.toml      una app y sus comprobaciones
    <datos>/centinela.db         historial (SQLite)

Una app nueva es un fichero nuevo en `apps/` (o un formulario en la web,
que escribe ese mismo fichero). Un fichero con errores no impide vigilar
el resto: se informa del error y se sigue.
"""

from __future__ import annotations

import os
import re
import tempfile
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import mantenimiento
from .avisos import Destino
from .mantenimiento import Ventana
from .tipos import TIPOS, ErrorValidacion


class ErrorConfig(Exception):
    """El fichero de configuración no existe o no es válido."""


# --- Rutas -----------------------------------------------------------------

@dataclass(frozen=True)
class Rutas:
    config: Path
    datos: Path

    @property
    def general(self) -> Path:
        return self.config / "centinela.toml"

    @property
    def apps(self) -> Path:
        return self.config / "apps"

    @property
    def base_de_datos(self) -> Path:
        return self.datos / "centinela.db"

    @classmethod
    def por_defecto(cls) -> Rutas:
        casa = Path.home()
        config = os.environ.get("CENTINELA_CONFIG_DIR") or Path(
            os.environ.get("XDG_CONFIG_HOME") or casa / ".config") / "centinela"
        datos = os.environ.get("CENTINELA_DATA_DIR") or Path(
            os.environ.get("XDG_DATA_HOME") or casa / ".local" / "share") / "centinela"
        return cls(Path(config), Path(datos))

    def preparar(self) -> None:
        """Crea las carpetas y un centinela.toml comentado si aún no existen."""
        self.apps.mkdir(parents=True, exist_ok=True)
        self.datos.mkdir(parents=True, exist_ok=True)
        # Aquí están el hash de la clave, las sesiones y las claves de los latidos.
        for carpeta in (self.config, self.datos):
            os.chmod(carpeta, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
        if not self.general.exists():
            escribir_atomico(self.general, GENERAL_INICIAL)


GENERAL_INICIAL = """\
# Ajustes generales de Centinela. Cada app va en su propio fichero dentro de
# apps/ (o se añade desde la web). Todos los valores son opcionales.

[general]
escuchar = "127.0.0.1:8020"   # host:puerto del panel y de /estado
intervalo = 30                # segundos entre rondas de comprobaciones
fallos_para_alerta = 2        # rondas seguidas fallando para dar algo por caído
tiempo_maximo = 5             # segundos de espera por comprobación
gracia_arranque = 180         # segundos tras encender el servidor sin abrir incidentes
panel_publico = false         # true: cualquiera ve el panel (para editar hace falta clave)
# dominios = ["centinela.ejemplo.com"]    # si se entra por un túnel o un proxy
# clave_desde_fuera = false               # desde fuera de este equipo, solo se entra con un pase de Timón
# timon = "https://timon.ejemplo.com"     # a dónde lleva entonces la entrada
# carpetas_ficheros = ["~/copias"]        # dónde puede mirar una comprobación «fichero» creada desde la web
# docker = "/var/run/docker.sock"
# grupos = ["Aplicaciones", "Webs", "Infraestructura"]   # orden en el panel
# mantenimiento = ["dom 04:00-05:00"]   # ratos en los que un fallo no abre incidentes

# Un POST cuando algo cae o se recupera (ntfy, un webhook propio…). Apagado si no hay url.
# [avisos]
# url = "https://ntfy.sh/mi-tema-secreto"
# formato = "texto"           # texto | json
# autorizacion = "Bearer …"   # opcional
"""


# --- Modelo ----------------------------------------------------------------

@dataclass(frozen=True)
class Comprobacion:
    app_id: str
    app_nombre: str
    nombre: str
    tipo: str
    activa: bool
    opciones: dict = field(hash=False, compare=False)

    @property
    def clave(self) -> str:
        """Identificador estable para el historial (no cambia al renombrar la app)."""
        return f"{self.app_id}/{self.nombre}"

    @property
    def etiqueta(self) -> str:
        return f"{self.app_nombre}/{self.nombre}"


@dataclass(frozen=True)
class App:
    id: str
    nombre: str
    grupo: str
    descripcion: str
    activa: bool
    comprobaciones: tuple[Comprobacion, ...]
    mantenimiento: tuple[Ventana, ...] = ()

    @property
    def vigiladas(self) -> list[Comprobacion]:
        return [c for c in self.comprobaciones if c.activa] if self.activa else []


@dataclass(frozen=True)
class General:
    host: str = "127.0.0.1"
    puerto: int = 8020
    intervalo: float = 30.0
    fallos_para_alerta: int = 2
    tiempo_maximo: float = 5.0
    # Segundos tras encender el servidor en que lo que falla cuenta como «arrancando».
    gracia_arranque: float = 180.0
    panel_publico: bool = False
    docker: str = "/var/run/docker.sock"
    grupos: tuple[str, ...] = ("Aplicaciones", "Webs", "Infraestructura")
    mantenimiento: tuple[Ventana, ...] = ()
    avisos: Destino | None = None
    dominios: tuple[str, ...] = ()
    clave_desde_fuera: bool = True
    timon: str = ""
    carpetas_ficheros: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Config:
    general: General
    apps: tuple[App, ...] = ()
    # Ficheros de apps que no se han podido cargar (fichero → motivo).
    errores: dict[str, str] = field(default_factory=dict, hash=False, compare=False)

    def app(self, app_id: str) -> App | None:
        return next((a for a in self.apps if a.id == app_id), None)

    def vigiladas(self) -> list[Comprobacion]:
        return [c for a in self.apps for c in a.vigiladas]

    def por_grupo(self) -> list[tuple[str, list[App]]]:
        grupos: dict[str, list[App]] = {}
        for a in self.apps:
            grupos.setdefault(a.grupo, []).append(a)
        orden = {g: i for i, g in enumerate(self.general.grupos)}
        return sorted(grupos.items(), key=lambda g: (orden.get(g[0], len(orden)), g[0].lower()))


# --- Lectura ---------------------------------------------------------------

CLAVES_GENERAL = {"escuchar", "intervalo", "fallos_para_alerta", "tiempo_maximo",
                  "gracia_arranque", "panel_publico", "docker", "grupos", "mantenimiento",
                  "dominios", "clave_desde_fuera", "timon", "carpetas_ficheros"}
CLAVES_AVISOS = {"url", "formato", "autorizacion"}
CLAVES_APP = {"nombre", "grupo", "descripcion", "activa", "mantenimiento", "comprobacion"}
CLAVES_COMPROBACION = {"tipo", "nombre", "activa"}
ID_VALIDO = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def leer_toml(ruta: Path) -> dict:
    try:
        with open(ruta, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError as e:
        raise ErrorConfig(f"no existe {ruta}") from e
    except tomllib.TOMLDecodeError as e:
        raise ErrorConfig(f"TOML no válido: {e}") from e


def cargar(rutas: Rutas) -> Config:
    general = interpretar_general(leer_toml(rutas.general))
    apps, errores = [], {}
    for ruta in sorted(rutas.apps.glob("*.toml")):
        try:
            if not ID_VALIDO.match(ruta.stem):
                raise ErrorConfig("el nombre del fichero solo puede tener minúsculas, "
                                  "números y guiones")
            apps.append(interpretar_app(ruta.stem, leer_toml(ruta)))
        except ErrorConfig as e:
            errores[ruta.name] = str(e)
    return Config(general, tuple(sorted(apps, key=lambda a: a.nombre.lower())), errores)


def interpretar_general(datos: dict) -> General:
    _sin_claves_extra(datos, {"general", "avisos"}, "el nivel superior")
    g = datos.get("general", {})
    _sin_claves_extra(g, CLAVES_GENERAL, "[general]")
    host, puerto = _direccion(g.get("escuchar", "127.0.0.1:8020"))
    intervalo = _numero(g, "intervalo", 30, minimo=5)
    tiempo = _numero(g, "tiempo_maximo", 5, minimo=0.5)
    if tiempo >= intervalo:
        raise ErrorConfig("[general] tiempo_maximo debe ser menor que intervalo")
    timon = _texto(g, "timon", sitio="[general]").rstrip("/")
    partes = urlsplit(timon)
    if timon and (partes.scheme not in ("http", "https") or not partes.hostname or partes.path):
        raise ErrorConfig("[general] «timon» debe ser su dirección, sin nada detrás: https://timon.ejemplo.com")
    return General(
        host=host,
        puerto=puerto,
        intervalo=intervalo,
        fallos_para_alerta=int(_numero(g, "fallos_para_alerta", 2, minimo=1)),
        tiempo_maximo=tiempo,
        gracia_arranque=_numero(g, "gracia_arranque", 180, minimo=0),
        panel_publico=_booleano(g, "panel_publico", False, "[general]"),
        docker=str(g.get("docker", "/var/run/docker.sock")),
        grupos=_textos(g, "grupos", General.grupos),
        mantenimiento=_ventanas(g, "[general]"),
        avisos=_interpretar_avisos(datos.get("avisos", {})),
        dominios=tuple(d.strip().lower() for d in _textos(g, "dominios")),
        clave_desde_fuera=_booleano(g, "clave_desde_fuera", True, "[general]"),
        timon=timon,
        carpetas_ficheros=tuple(Path(c).expanduser() for c in _textos(g, "carpetas_ficheros")),
    )


def _interpretar_avisos(a: dict) -> Destino | None:
    _sin_claves_extra(a, CLAVES_AVISOS, "[avisos]")
    url = _texto(a, "url", sitio="[avisos]")
    formato = _texto(a, "formato", sitio="[avisos]") or "json"
    autorizacion = _texto(a, "autorizacion", sitio="[avisos]")
    if formato not in ("json", "texto"):
        raise ErrorConfig("[avisos] «formato» debe ser json o texto")
    if not (autorizacion.isascii() and autorizacion.isprintable()):
        raise ErrorConfig("[avisos] «autorizacion» tiene caracteres que no valen en una cabecera")
    if not url:
        return None
    partes = urlsplit(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErrorConfig("[avisos] «url» debe empezar por http:// o https://")
    return Destino(url, formato, autorizacion)


def interpretar_app(app_id: str, bruto: dict) -> App:
    _sin_claves_extra(bruto, CLAVES_APP, "la app")
    nombre = _texto(bruto, "nombre", obligatorio=True, sitio="la app")
    grupo = _texto(bruto, "grupo", sitio="la app") or "Aplicaciones"
    descripcion = _texto(bruto, "descripcion", sitio="la app")
    activa = _booleano(bruto, "activa", True, "la app")

    lista = bruto.get("comprobacion", [])
    if not isinstance(lista, list):
        raise ErrorConfig("«comprobacion» debe escribirse como [[comprobacion]]")
    comprobaciones: list[Comprobacion] = []
    usados: dict[str, int] = {}
    for j, c in enumerate(lista, start=1):
        sitio = f"comprobación n.º {j}"
        if not isinstance(c, dict):
            raise ErrorConfig(f"{sitio}: debe ser una tabla")
        tipo = c.get("tipo")
        if tipo not in TIPOS:
            raise ErrorConfig(f"{sitio}: «tipo» debe ser uno de: {', '.join(sorted(TIPOS))}")
        opciones = {k: v for k, v in c.items() if k not in CLAVES_COMPROBACION}
        try:
            opciones = TIPOS[tipo].validar_opciones(opciones)
        except ErrorValidacion as e:
            raise ErrorConfig(f"{sitio}: {e}") from e

        nombre_c = _texto(c, "nombre", sitio=sitio)
        if not nombre_c:
            n = usados.get(tipo, 0) + 1
            usados[tipo] = n
            nombre_c = tipo if n == 1 else f"{tipo}-{n}"
        if "/" in nombre_c:
            raise ErrorConfig(f"{sitio}: el nombre no puede contener «/»")
        if any(x.nombre == nombre_c for x in comprobaciones):
            raise ErrorConfig(f"comprobación «{nombre_c}» repetida")
        comprobaciones.append(Comprobacion(
            app_id, nombre, nombre_c, tipo, _booleano(c, "activa", True, sitio), opciones))
    return App(app_id, nombre, grupo, descripcion, activa, tuple(comprobaciones),
               _ventanas(bruto, "la app"))


def _sin_claves_extra(tabla: dict, permitidas: set[str], sitio: str) -> None:
    # Así una errata («activo» por «activa») no pasa desapercibida.
    extra = set(tabla) - permitidas
    if extra:
        raise ErrorConfig(f"{sitio}: clave desconocida {', '.join(sorted(extra))}")


def _texto(tabla: dict, clave: str, obligatorio: bool = False, sitio: str = "") -> str:
    valor = tabla.get(clave, "")
    if not isinstance(valor, str):
        raise ErrorConfig(f"{sitio}: «{clave}» debe ser un texto")
    valor = valor.strip()
    if obligatorio and not valor:
        raise ErrorConfig(f"{sitio}: falta «{clave}»")
    return valor


def _textos(tabla: dict, clave: str, defecto: tuple[str, ...] = ()) -> tuple[str, ...]:
    lista = tabla.get(clave, list(defecto))
    if not isinstance(lista, list) or not all(isinstance(x, str) for x in lista):
        raise ErrorConfig(f"[general] «{clave}» debe ser una lista de textos")
    return tuple(lista)


def _ventanas(tabla: dict, sitio: str) -> tuple[Ventana, ...]:
    lista = tabla.get("mantenimiento", [])
    if not isinstance(lista, list) or not all(isinstance(x, str) for x in lista):
        raise ErrorConfig(f"{sitio}: «mantenimiento» debe ser una lista de textos")
    try:
        return tuple(mantenimiento.leer(x) for x in lista)
    except ValueError as e:
        raise ErrorConfig(f"{sitio}: {e}") from e


def _booleano(tabla: dict, clave: str, defecto: bool, sitio: str) -> bool:
    valor = tabla.get(clave, defecto)
    if not isinstance(valor, bool):
        raise ErrorConfig(f"{sitio}: «{clave}» debe ser true o false")
    return valor


def _numero(tabla: dict, clave: str, defecto: float, minimo: float) -> float:
    valor = tabla.get(clave, defecto)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or valor < minimo:
        raise ErrorConfig(f"[general] «{clave}» debe ser un número ≥ {minimo:g}")
    return float(valor)


def _direccion(texto: str) -> tuple[str, int]:
    host, sep, puerto = str(texto).rpartition(":")
    if not sep or not puerto.isdigit() or not 0 <= int(puerto) <= 65535:
        raise ErrorConfig("[general] «escuchar» debe tener la forma host:puerto")
    return host.strip("[]") or "127.0.0.1", int(puerto)


# --- Escritura -------------------------------------------------------------

def nuevo_id(nombre: str, existentes: set[str]) -> str:
    base = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:50] or "app"
    candidato, n = base, 2
    while candidato in existentes:
        candidato, n = f"{base}-{n}", n + 1
    return candidato


def guardar_app(rutas: Rutas, app_id: str, datos: dict) -> App:
    """Valida y escribe el fichero de una app. Devuelve la app interpretada."""
    if not ID_VALIDO.match(app_id):
        raise ErrorConfig("identificador de app no válido")
    app = interpretar_app(app_id, datos)
    escribir_atomico(rutas.apps / f"{app_id}.toml", app_a_toml(datos))
    return app


def borrar_app(rutas: Rutas, app_id: str) -> None:
    if not ID_VALIDO.match(app_id):
        raise ErrorConfig("identificador de app no válido")
    (rutas.apps / f"{app_id}.toml").unlink(missing_ok=True)


def app_a_toml(datos: dict) -> str:
    lineas = ["# Escrito por Centinela. Se puede editar a mano: los cambios se aplican solos.", ""]
    for clave in ("nombre", "grupo", "descripcion", "activa", "mantenimiento"):
        if datos.get(clave) not in (None, "", []):
            lineas.append(f"{clave} = {_valor_toml(datos[clave])}")
    for c in datos.get("comprobacion", []):
        lineas += ["", "[[comprobacion]]"]
        orden = ["nombre", "tipo", "activa"] + [k for k in c if k not in ("nombre", "tipo", "activa")]
        for clave in orden:
            if c.get(clave) is not None:
                lineas.append(f"{clave} = {_valor_toml(c[clave])}")
    return "\n".join(lineas) + "\n"


def _valor_toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        escapes = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
        cuerpo = "".join(escapes.get(ch, ch if ch >= " " and ch != "\x7f" else f"\\u{ord(ch):04x}")
                         for ch in v)
        return f'"{cuerpo}"'
    if isinstance(v, list):
        return "[" + ", ".join(_valor_toml(x) for x in v) + "]"
    raise TypeError(f"valor no admitido en TOML: {type(v).__name__}")


def escribir_atomico(ruta: Path, texto: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=f".{ruta.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
        os.replace(tmp, ruta)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
