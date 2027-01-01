"""Las páginas del panel y lo que hace cada formulario.

Cada función recibe la petición (el manejador de `servidor.py`) y termina lanzando una `Respuesta`.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from ..autenticacion import DURACION_SESION, Autenticacion
from ..config import ErrorConfig, borrar_app, guardar_app, leer_toml, nuevo_id
from ..descubrimiento import candidatos_docker
from ..pases import PaseNoValido
from ..tipos import TIPOS, ErrorValidacion
from . import vistas
from .respuesta import Respuesta, redirigir
from .vistas import Vista

log = logging.getLogger("centinela")

ESTATICOS = Path(__file__).parent / "estaticos"
TIPOS_ESTATICOS = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                   ".png": "image/png", ".webmanifest": "application/manifest+json"}
# Sin sesión: el navegador pide el manifiesto y los iconos sin la cookie.
ESTATICOS_PUBLICOS = ("estilos.css", "icono.svg", "icono-180.png", "icono-192.png",
                      "icono-512.png", "manifest.webmanifest")
# Aquí llega el formulario que manda Timón: es la única ruta que los acepta de otro origen.
RUTA_PASE = "/entrar/timon"
SIEMPRE_ABIERTAS = {"/estado", "/entrar", RUTA_PASE, *(f"/{n}" for n in ESTATICOS_PUBLICOS)}
# Lo llaman tareas programadas, sin sesión: la clave de la propia dirección es el permiso.
PREFIJO_LATIDO = "/latido/"
SEGMENTO = r"([^/]+)"

RUTAS: list = []  # (método, patrón, función, si hay que haber entrado)


def r(metodo, patron, admin=False):
    def decorador(funcion):
        RUTAS.append((metodo, re.compile(patron), funcion, admin))
        return funcion
    return decorador


# --- público --------------------------------------------------------

@r("GET", r"/estado")
def estado(h):
    datos = h.vista.monitor.instantanea()
    if not (h.admin or h.vista.config.general.panel_publico):
        # Sin sesión y con el panel privado, solo el veredicto: nada de qué se vigila.
        datos = {k: datos[k] for k in ("estado", "ultima_ronda")}
    raise Respuesta(200 if datos["estado"] == "ok" else 503,
                    json.dumps(datos, ensure_ascii=False, indent=2),
                    tipo="application/json; charset=utf-8")


@r("GET", "/(" + "|".join(re.escape(n) for n in ESTATICOS_PUBLICOS) + ")")
def estatico(h, nombre):
    ruta = ESTATICOS / nombre
    raise Respuesta(200, ruta.read_bytes(), {"Cache-Control": "public, max-age=86400"},
                    tipo=TIPOS_ESTATICOS[ruta.suffix])


@r("GET", rf"{PREFIJO_LATIDO}{SEGMENTO}(/fallo)?")
@r("POST", rf"{PREFIJO_LATIDO}{SEGMENTO}(/fallo)?")
def latido(h, clave, fallo=None):
    mensaje = " ".join((h.campo("mensaje") or "").split())
    if not h.vista.monitor.latido(clave, ok=fallo is None, mensaje=mensaje):
        raise Respuesta(404, "clave desconocida\n", tipo="text/plain; charset=utf-8")
    raise Respuesta(200, "ok\n", tipo="text/plain; charset=utf-8")


@r("GET", r"/")
def panel(h):
    raise Respuesta(200, vistas.panel(h.vista))


@r("GET", r"/servidor")
def servidor(h):
    raise Respuesta(200, vistas.servidor(h.vista))


@r("GET", r"/incidentes")
def incidentes(h):
    raise Respuesta(200, vistas.incidentes(h.vista))


@r("GET", rf"/app/{SEGMENTO}")
def app(h, app_id):
    periodo = (h.consulta.get("periodo") or ["24h"])[0]
    if periodo not in vistas.PERIODOS:
        periodo = "24h"
    raise Respuesta(200, vistas.detalle_app(h.vista, _app(h, app_id), periodo))


# --- sesión ---------------------------------------------------------

@r("GET", r"/entrar")
def entrar(h):
    if h.admin:
        raise redirigir("/")
    if not h.vista.hay_clave:
        raise Respuesta(200, vistas.entrar(h.vista, "Aún no hay clave: créala en el servidor "
                                                    "con «python3 -m centinela clave».", h.pide_timon()))
    raise Respuesta(200, vistas.entrar(h.vista, por_timon=h.pide_timon()))


@r("POST", r"/entrar")
def entrar_post(h):
    auth: Autenticacion = h.server.auth
    if h.pide_timon():
        raise Respuesta(403, vistas.entrar(h.vista, por_timon=True))
    if not auth.intentar(h.ip()):
        log.warning("demasiados intentos de entrar desde %s", h.ip())
        raise Respuesta(429, vistas.entrar(h.vista, "Demasiados intentos. Espera unos minutos."))
    if not auth.comprobar_clave(h.campo("clave") or ""):
        log.warning("clave incorrecta desde %s", h.ip())
        raise Respuesta(401, vistas.entrar(h.vista, "Clave incorrecta."))
    auth.perdonar(h.ip())
    raise redirigir("/", _sesion_nueva(h, "la clave"))


@r("POST", RUTA_PASE)
def entrar_con_pase(h):
    auth: Autenticacion = h.server.auth
    if not auth.pases.activos:
        raise Respuesta(404, vistas.error(h.vista, 404, "No existe esta página"))
    if not h.vista.hay_clave:
        raise redirigir("/entrar")
    try:
        auth.pases.comprobar(h.campo("pase") or "", h.headers.get("Host", ""))
    except PaseNoValido as e:
        if not h.admin:
            log.warning("pase de Timón rechazado desde %s: %s", h.ip(), e)
            raise Respuesta(403, vistas.entrar(h.vista, "Este pase ya no vale. Vuelve a abrir Centinela desde Timón"
                                                        + (" o entra con la clave." if not h.pide_timon() else "."),
                                               h.pide_timon()))
    raise Respuesta(200, vistas.adentro(), {} if h.admin else _sesion_nueva(h, "un pase de Timón"))


@r("POST", r"/salir", admin=True)
def salir(h):
    h.server.auth.cerrar_sesion(h.sesion)
    raise redirigir("/", _galleta(h, "", 0))


# --- alta rápida de una página -------------------------------------------

@r("GET", r"/nueva-pagina", admin=True)
def nueva_pagina(h):
    raise Respuesta(200, vistas.form_pagina(h.vista, {}, []))


@r("POST", r"/nueva-pagina", admin=True)
def nueva_pagina_post(h):
    valores = {k: (h.campo(k) or "").strip() for k in ("nombre", "url", "grupo", "contiene")}
    comprobacion = {"nombre": "web", "tipo": "http", "url": valores["url"]}
    if valores["contiene"]:
        comprobacion["contiene"] = valores["contiene"]
    datos = {"nombre": valores["nombre"], "grupo": valores["grupo"] or "Webs",
             "comprobacion": [comprobacion]}
    try:
        app_id = _crear(h, datos)
    except ErrorConfig as e:
        raise Respuesta(422, vistas.form_pagina(h.vista, valores, [str(e)]))
    raise redirigir(f"/app/{vistas.q(app_id)}")


# --- apps -----------------------------------------------------------------

@r("GET", r"/nueva-app", admin=True)
def nueva_app(h):
    raise Respuesta(200, vistas.form_app(h.vista, {}, []))


@r("POST", r"/nueva-app", admin=True)
def nueva_app_post(h):
    valores = {k: (h.campo(k) or "").strip()
               for k in ("nombre", "grupo", "descripcion", "mantenimiento")}
    datos = {"nombre": valores["nombre"], "grupo": valores["grupo"] or "Aplicaciones",
             "descripcion": valores["descripcion"],
             "mantenimiento": _lista(valores["mantenimiento"]), "comprobacion": []}
    try:
        app_id = _crear(h, datos)
    except ErrorConfig as e:
        raise Respuesta(422, vistas.form_app(h.vista, valores, [str(e)]))
    raise redirigir(f"/app/{vistas.q(app_id)}/nueva")


@r("GET", rf"/app/{SEGMENTO}/editar", admin=True)
def editar_app(h, app_id):
    app = _app(h, app_id)
    valores = {"nombre": app.nombre, "grupo": app.grupo, "descripcion": app.descripcion,
               "mantenimiento": ", ".join(_bruto(h, app_id).get("mantenimiento", [])),
               "activa": app.activa}
    raise Respuesta(200, vistas.form_app(h.vista, valores, [], app))


@r("POST", rf"/app/{SEGMENTO}/editar", admin=True)
def editar_app_post(h, app_id):
    app = _app(h, app_id)
    valores = {k: (h.campo(k) or "").strip()
               for k in ("nombre", "grupo", "descripcion", "mantenimiento")}
    valores["activa"] = h.campo("activa") is not None
    try:
        datos = _bruto(h, app_id)
        datos.update(valores, mantenimiento=_lista(valores["mantenimiento"]))
        if datos["activa"]:
            del datos["activa"]
        _guardar(h, app_id, datos)
    except ErrorConfig as e:
        raise Respuesta(422, vistas.form_app(h.vista, valores, [str(e)], app))
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("POST", rf"/app/{SEGMENTO}/alternar", admin=True)
def alternar_app(h, app_id):
    app = _app(h, app_id)
    datos = _bruto(h, app_id)
    _alternar(datos, app.activa)
    _guardar(h, app_id, datos)
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("POST", rf"/app/{SEGMENTO}/mantenimiento", admin=True)
def mantenimiento_app(h, app_id):
    _app(h, app_id)
    minutos = h.campo("minutos") or ""
    if minutos == "0":
        h.vista.monitor.reanudar(app_id)
    elif minutos.isdecimal() and int(minutos) in vistas.PAUSAS:
        h.vista.monitor.pausar(app_id, int(minutos) * 60)
    else:
        raise Respuesta(400, vistas.error(h.vista, 400, "Duración no válida"))
    h.vista.monitor.despertar()
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("GET", rf"/app/{SEGMENTO}/borrar", admin=True)
def borrar_app_pregunta(h, app_id):
    app = _app(h, app_id)
    raise Respuesta(200, vistas.confirmar_borrado(
        h.vista, f"la app «{app.nombre}»", f"{vistas.url_app(app)}/borrar", vistas.url_app(app)))


@r("POST", rf"/app/{SEGMENTO}/borrar", admin=True)
def borrar_app_post(h, app_id):
    _app(h, app_id)
    borrar_app(h.vista.monitor.rutas, app_id)
    _aplicar(h)
    raise redirigir("/")


# --- comprobaciones ---------------------------------------------------

@r("GET", rf"/app/{SEGMENTO}/nueva", admin=True)
def nueva_comprobacion(h, app_id):
    app = _app(h, app_id)
    tipo = (h.consulta.get("tipo") or [None])[0]
    if tipo not in TIPOS:
        raise Respuesta(200, vistas.elegir_tipo(h.vista, app))
    propuestos = {f"o_{c.nombre}": c.generar() for c in TIPOS[tipo].campos if c.generar}
    raise Respuesta(200, vistas.form_comprobacion(h.vista, app, TIPOS[tipo], propuestos, []))


@r("POST", rf"/app/{SEGMENTO}/nueva", admin=True)
def nueva_comprobacion_post(h, app_id):
    app = _app(h, app_id)
    tipo = (h.consulta.get("tipo") or [None])[0]
    if tipo not in TIPOS:
        raise Respuesta(400, vistas.error(h.vista, 400, "Tipo de comprobación desconocido"))
    valores = {k: v[0] for k, v in h.formulario.items()}
    try:
        datos = _bruto(h, app_id)
        existentes = {c.nombre for c in app.comprobaciones}
        nueva = _comprobacion_desde_formulario(h, tipo, existentes)
        datos.setdefault("comprobacion", []).append(nueva)
        _guardar(h, app_id, datos)
    except (ErrorConfig, ErrorValidacion) as e:
        raise Respuesta(422, vistas.form_comprobacion(
            h.vista, app, TIPOS[tipo], valores, [str(e)]))
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("GET", rf"/app/{SEGMENTO}/c/{SEGMENTO}/editar", admin=True)
def editar_comprobacion(h, app_id, nombre):
    app, c, _ = _comprobacion(h, app_id, nombre)
    valores = {"nombre": c.nombre, "activa": c.activa,
               **{f"o_{k}": v for k, v in c.opciones.items()}}
    raise Respuesta(200, vistas.form_comprobacion(h.vista, app, TIPOS[c.tipo], valores, [], c))


@r("POST", rf"/app/{SEGMENTO}/c/{SEGMENTO}/editar", admin=True)
def editar_comprobacion_post(h, app_id, nombre):
    app, c, indice = _comprobacion(h, app_id, nombre)
    valores = {k: v[0] for k, v in h.formulario.items()}
    valores["activa"] = "activa" in h.formulario
    try:
        datos = _bruto(h, app_id)
        otros = {x.nombre for x in app.comprobaciones if x.nombre != c.nombre}
        nueva = _comprobacion_desde_formulario(h, c.tipo, otros, c.opciones)
        if not valores["activa"]:
            nueva["activa"] = False
        datos["comprobacion"][indice] = nueva
        _guardar(h, app_id, datos)
    except (ErrorConfig, ErrorValidacion) as e:
        raise Respuesta(422, vistas.form_comprobacion(
            h.vista, app, TIPOS[c.tipo], valores, [str(e)], c))
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("POST", rf"/app/{SEGMENTO}/c/{SEGMENTO}/alternar", admin=True)
def alternar_comprobacion(h, app_id, nombre):
    _, c, indice = _comprobacion(h, app_id, nombre)
    datos = _bruto(h, app_id)
    _alternar(datos["comprobacion"][indice], c.activa)
    _guardar(h, app_id, datos)
    raise redirigir(f"/app/{vistas.q(app_id)}")


@r("GET", rf"/app/{SEGMENTO}/c/{SEGMENTO}/borrar", admin=True)
def borrar_comprobacion_pregunta(h, app_id, nombre):
    app, c, _ = _comprobacion(h, app_id, nombre)
    url = vistas.url_comprobacion(c)
    raise Respuesta(200, vistas.confirmar_borrado(
        h.vista, f"la comprobación «{c.nombre}»", f"{url}/borrar", vistas.url_app(app)))


@r("POST", rf"/app/{SEGMENTO}/c/{SEGMENTO}/borrar", admin=True)
def borrar_comprobacion_post(h, app_id, nombre):
    _, _, indice = _comprobacion(h, app_id, nombre)
    datos = _bruto(h, app_id)
    del datos["comprobacion"][indice]
    _guardar(h, app_id, datos)
    raise redirigir(f"/app/{vistas.q(app_id)}")


# --- descubrir ------------------------------------------------------------

@r("GET", r"/descubrir", admin=True)
def descubrir(h):
    try:
        candidatos = candidatos_docker(h.vista.config)
    except OSError:
        raise Respuesta(200, vistas.descubrir(
            h.vista, [], "No se puede hablar con Docker en este equipo (¿está instalado y "
                         "tiene permiso el usuario que ejecuta Centinela?)."))
    raise Respuesta(200, vistas.descubrir(h.vista, candidatos))


@r("POST", r"/descubrir", admin=True)
def descubrir_post(h):
    campo = "proyecto" if h.campo("proyecto") else "contenedor"
    valor = (h.campo(campo) or "").strip()
    datos = {"nombre": valor, "grupo": "Aplicaciones", "comprobacion": [
        {"nombre": "contenedores" if campo == "proyecto" else "contenedor",
         "tipo": "docker", campo: valor}]}
    try:
        app_id = _crear(h, datos)
    except ErrorConfig as e:
        raise Respuesta(422, vistas.error(h.vista, 422, str(e)))
    raise redirigir(f"/app/{vistas.q(app_id)}")


# --- ayudas de las rutas -------------------------------------------------------

def _sesion_nueva(h, con: str) -> dict:
    """Abre una sesión, deja apuntado quién ha entrado y devuelve la cabecera que la entrega."""
    log.info("entrada con %s desde %s (%s)", con, h.ip(), h.agente() or "sin navegador")
    return _galleta(h, h.server.auth.crear_sesion(h.ip(), h.agente()), DURACION_SESION)


def _galleta(h, valor: str, edad: int) -> dict:
    seguro = "; Secure" if h.es_https() else ""
    return {"Set-Cookie": f"{h.nombre_cookie()}={valor}; Path=/; HttpOnly; SameSite=Strict; Max-Age={edad}{seguro}"}


def _app(h, app_id):
    app = h.vista.config.app(app_id)
    if app is None:
        raise Respuesta(404, vistas.error(h.vista, 404, "No existe esta app"))
    return app


def _comprobacion(h, app_id, nombre):
    app = _app(h, app_id)
    for i, c in enumerate(app.comprobaciones):
        if c.nombre == nombre:
            return app, c, i
    raise Respuesta(404, vistas.error(h.vista, 404, "No existe esta comprobación"))


def _bruto(h, app_id) -> dict:
    """El contenido del fichero de la app tal cual, para modificarlo."""
    return leer_toml(h.vista.monitor.rutas.apps / f"{app_id}.toml")


def _guardar(h, app_id, datos) -> None:
    guardar_app(h.vista.monitor.rutas, app_id, datos)
    _aplicar(h)


def _crear(h, datos) -> str:
    rutas = h.vista.monitor.rutas
    existentes = {p.stem for p in rutas.apps.glob("*.toml")}
    app_id = nuevo_id(datos.get("nombre", ""), existentes)
    _guardar(h, app_id, datos)
    return app_id


def _aplicar(h) -> None:
    monitor = h.vista.monitor
    monitor.recargar(forzar=True)
    monitor.despertar()
    # La vista de esta petición se creó con la configuración anterior.
    h.vista = Vista(monitor, h.vista.admin, h.vista.csrf, h.vista.hay_clave)


def _lista(texto: str) -> list[str]:
    return [x.strip() for x in texto.split(",") if x.strip()]


def _alternar(tabla: dict, activa: bool) -> None:
    # «activa = true» es el valor por defecto: no se escribe.
    if activa:
        tabla["activa"] = False
    else:
        tabla.pop("activa", None)


def _comprobacion_desde_formulario(h, tipo: str, existentes: set[str], anterior: dict | None = None) -> dict:
    """Convierte el formulario en una [[comprobacion]] del fichero de la app."""
    t = TIPOS[tipo]
    nombre = (h.campo("nombre") or "").strip()
    if not nombre:
        # El nombre se guarda siempre: si se generase al leer, podría cambiar y perder el historial.
        nombre, n = tipo, 2
        while nombre in existentes:
            nombre, n = f"{tipo}-{n}", n + 1
    if nombre in existentes:
        raise ErrorValidacion(f"ya hay una comprobación llamada «{nombre}» en esta app")
    resultado = {"nombre": nombre, "tipo": tipo}
    for campo in t.campos:
        valor = campo.desde_formulario(h.campo(f"o_{campo.nombre}"))
        # Los opcionales con su valor por defecto no se escriben.
        if valor is not None and (campo.obligatorio or valor != campo.defecto):
            resultado[campo.nombre] = valor
    if tipo == "fichero" and resultado.get("ruta") != (anterior or {}).get("ruta"):
        _exigir_carpeta(h, resultado.get("ruta", ""))
    return resultado


def _exigir_carpeta(h, ruta: str) -> None:
    """Esta comprobación enseña lo que hay en un fichero, y pregunta si contiene un texto. Desde la web solo se puede
    pedir en las carpetas de `carpetas_ficheros`: quien se cuele en el panel no debe poder leer claves del servidor."""
    permitidas = h.vista.config.general.carpetas_ficheros
    try:
        real = Path(ruta).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        raise ErrorValidacion("«Ruta del fichero» no es una ruta válida") from None
    if not any(real.is_relative_to(c.resolve()) for c in permitidas):
        donde = ", ".join(str(c) for c in permitidas) or "ninguna"
        raise ErrorValidacion("desde la web solo se pueden vigilar ficheros de las carpetas de «carpetas_ficheros» "
                              f"(ahora: {donde}). Añade la suya en centinela.toml")
