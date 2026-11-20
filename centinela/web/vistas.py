"""Páginas HTML del panel.

Quien no ha entrado con la clave ve el estado, las estadísticas y los
incidentes, pero no qué se vigila exactamente (URL, contenedores, unidades)
ni los datos técnicos de cada comprobación.
"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass
from html import escape as e

from .. import __version__
from ..almacen import GLOBAL
from ..config import App, Comprobacion
from ..monitor import Monitor
from ..tipos import TIPOS, Tipo
from . import graficos
from .formato import duracion, fecha_hora, hace, ms, porcentaje

PERIODOS = {"24h": ("24 horas", 86400, "%H:%M"),
            "7d": ("7 días", 7 * 86400, "%d/%m %H:%M"),
            "30d": ("30 días", 30 * 86400, "%d/%m")}

ETIQUETAS = {"ok": "Funciona", "fallo": "Caída", "pendiente": "Comprobando…",
             "desactivada": "Desactivada", "vacia": "Sin comprobaciones"}


@dataclass(frozen=True)
class Vista:
    monitor: Monitor
    admin: bool
    csrf: str
    hay_clave: bool

    @property
    def config(self):
        return self.monitor.config

    @property
    def almacen(self):
        return self.monitor.almacen


def q(texto: str) -> str:
    return urllib.parse.quote(texto, safe="")


def url_app(app: App) -> str:
    return f"/app/{q(app.id)}"


def url_comprobacion(c: Comprobacion) -> str:
    return f"/app/{q(c.app_id)}/c/{q(c.nombre)}"


# --- piezas comunes ------------------------------------------------------------

def pagina(v: Vista, titulo: str, cuerpo: str, refresco: int | None = None) -> str:
    meta = f'<meta http-equiv="refresh" content="{refresco}">' if refresco else ""
    if v.admin:
        menu = (f'<a href="/nueva-pagina">Añadir página</a><a href="/nueva-app">Añadir app</a>'
                f'<a href="/descubrir">Descubrir</a>'
                f'<form method="post" action="/salir">{campo_csrf(v)}'
                f'<button class="enlace">Salir</button></form>')
    elif v.hay_clave:
        menu = '<a href="/entrar">Entrar</a>'
    else:
        menu = ""
    ultima = v.monitor.ultima_ronda
    pie = f"Última comprobación {hace(ultima)}" if ultima else "Todavía no hay comprobaciones"
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
{meta}<title>{e(titulo)} · Centinela</title>
<link rel="icon" href="/icono.svg" type="image/svg+xml">
<link rel="stylesheet" href="/estilos.css?v={__version__}">
</head><body>
<header class="cabecera"><div class="contenedor">
<a class="marca" href="/"><img src="/icono.svg" alt="" width="22" height="22">Centinela</a>
<nav><a href="/">Panel</a><a href="/incidentes">Incidentes</a>{menu}</nav>
</div></header>
<main class="contenedor">{cuerpo}</main>
<footer class="contenedor pie">{pie} · <a href="/estado">/estado</a></footer>
</body></html>"""


def campo_csrf(v: Vista) -> str:
    return f'<input type="hidden" name="csrf" value="{e(v.csrf)}">'


def boton_post(v: Vista, accion: str, texto: str, clase: str = "secundario") -> str:
    return (f'<form method="post" action="{e(accion)}" class="en-linea">{campo_csrf(v)}'
            f'<button class="{clase}">{e(texto)}</button></form>')


def pastilla(estado: str) -> str:
    return f'<span class="pastilla {estado}">{ETIQUETAS[estado]}</span>'


def avisos(v: Vista) -> str:
    if not v.admin:
        return ""
    return "".join(f'<p class="aviso">{e(a)}</p>' for a in v.monitor.avisos())


def dato(etiqueta: str, valor: str, clase: str = "") -> str:
    return (f'<div class="dato {clase}"><span class="etiqueta">{e(etiqueta)}</span>'
            f'<span class="valor">{valor}</span></div>')


def latencia_media_24h(v: Vista, app: App) -> float | None:
    medias = []
    desde = int(time.time()) - 86400
    for c in app.vigiladas:
        if TIPOS[c.tipo].mide_latencia:
            r = v.almacen.resumen_latencia(c.clave, desde)
            if r:
                medias.append(r["media"])
    return sum(medias) / len(medias) if medias else None


# --- panel ---------------------------------------------------------------------

def panel(v: Vista) -> str:
    config = v.config
    ahora = int(time.time())
    instantanea = v.monitor.instantanea()
    vigiladas = config.vigiladas()
    apps_ids = [a.id for a in config.apps]
    dias = v.almacen.por_dias(apps_ids, 30)
    disp_24 = v.almacen.disponibilidad([GLOBAL, *apps_ids], ahora - 86400)
    disp_30 = v.almacen.disponibilidad([GLOBAL, *apps_ids], ahora - 30 * 86400)
    abiertos = v.almacen.incidentes_abiertos()

    if not config.apps:
        return pagina(v, "Panel", avisos(v) + panel_vacio(v))

    fallan = instantanea["fallan"]
    if instantanea["estado"] == "ok":
        titular = ("ok", "Todo funciona",
                   f"{len(vigiladas)} comprobaciones en {sum(1 for a in config.apps if a.vigiladas)} apps")
    elif fallan:
        n = len(fallan)
        titular = ("fallo", "1 comprobación caída" if n == 1 else f"{n} comprobaciones caídas",
                   ", ".join(fallan))
    else:
        titular = ("fallo", "El monitor no está comprobando", "; ".join(instantanea["avisos"]))

    resumen = f"""<section class="titular {titular[0]}">
<div><h1>{e(titular[1])}</h1><p>{e(titular[2])}</p></div>
<div class="datos">
{dato("Disponibilidad 24 h", porcentaje(disp_24.get(GLOBAL)))}
{dato("Disponibilidad 30 días", porcentaje(disp_30.get(GLOBAL)))}
{dato("Incidentes abiertos", str(len(abiertos)), "alerta" if abiertos else "")}
</div></section>"""

    grupos = []
    for grupo, apps in config.por_grupo():
        tarjetas = []
        for app in apps:
            estado = v.monitor.estado_app(app)
            latencia = latencia_media_24h(v, app)
            extra = f" · respuesta media {ms(latencia)}" if latencia is not None else ""
            n = len(app.vigiladas)
            descripcion = f'<p class="descripcion">{e(app.descripcion)}</p>' if app.descripcion else ""
            tarjetas.append(f"""<a class="tarjeta {estado}" href="{url_app(app)}">
<div class="tarjeta-cabeza"><h3>{e(app.nombre)}</h3>{pastilla(estado)}</div>
{descripcion}
{graficos.barras_dias(dias[app.id], f"Disponibilidad diaria de {app.nombre}")}
<p class="pie-tarjeta"><span>30 días: <b>{porcentaje(disp_30.get(app.id))}</b></span>
<span>{n} {"comprobación" if n == 1 else "comprobaciones"}{extra}</span></p>
</a>""")
        grupos.append(f'<section class="grupo"><h2>{e(grupo)}</h2>'
                      f'<div class="rejilla">{"".join(tarjetas)}</div></section>')

    recientes = v.almacen.incidentes(limite=6)
    lista = lista_incidentes(v, recientes) if recientes else '<p class="suave">Ningún incidente registrado.</p>'
    return pagina(v, "Panel", avisos(v) + resumen + aviso_sin_clave(v) + "".join(grupos)
                  + f'<section class="grupo"><h2>Últimos incidentes</h2>{lista}'
                  f'<p><a href="/incidentes">Ver todos</a></p></section>', refresco=60)


def aviso_sin_clave(v: Vista) -> str:
    if v.hay_clave:
        return ""
    return ('<p class="nota">El panel es de solo lectura porque aún no hay clave de '
            'administración. Créala en el servidor con <code>python3 -m centinela clave</code> '
            'para añadir y editar apps desde aquí.</p>')


def panel_vacio(v: Vista) -> str:
    if v.admin:
        acciones = ('<p class="acciones"><a class="boton" href="/nueva-pagina">Añadir una página web</a>'
                    '<a class="boton secundario" href="/nueva-app">Añadir una app</a>'
                    '<a class="boton secundario" href="/descubrir">Descubrir contenedores</a></p>')
    else:
        acciones = aviso_sin_clave(v) + (
            '<p class="suave">También puedes crear apps a mano: un fichero TOML por app en '
            f'<code>{e(str(v.monitor.rutas.apps))}</code>. Tienes ejemplos en la carpeta '
            '<code>ejemplos/</code> del repositorio.</p>' if not v.hay_clave else "")
    return f"""<section class="vacio">
<h1>Aún no vigilas nada</h1>
<p>Añade las páginas web, contenedores, puertos o servicios que quieras vigilar. Centinela los
comprobará cada {v.config.general.intervalo:g} segundos, guardará su historial y resumirá su
estado en <a href="/estado">/estado</a>, que responde 200 si todo funciona y 503 si algo falla.</p>
{acciones}</section>"""


def lista_incidentes(v: Vista, incidentes) -> str:
    etiquetas = {c.clave: (a, c) for a in v.config.apps for c in a.comprobaciones}
    filas = []
    for inc in incidentes:
        app, c = etiquetas.get(inc.clave, (None, None))
        nombre = (f'<a href="{url_app(app)}">{e(app.nombre)}</a> · {e(c.nombre)}'
                  if app else e(inc.clave))
        estado = ('<span class="pastilla fallo">En curso</span>' if inc.fin is None
                  else '<span class="pastilla resuelto">Resuelto</span>')
        filas.append(f"""<li><div class="incidente-cabeza">{estado}<b>{nombre}</b></div>
<p>{e(inc.detalle)}</p>
<p class="suave">{fecha_hora(inc.inicio)} · {"dura ya" if inc.fin is None else "duró"}
{duracion(inc.duracion)}</p></li>""")
    return f'<ul class="incidentes">{"".join(filas)}</ul>'


def incidentes(v: Vista) -> str:
    lista = v.almacen.incidentes(limite=200)
    abiertos = [i for i in lista if i.fin is None]
    cerrados = [i for i in lista if i.fin is not None]
    total = sum(i.duracion for i in cerrados)
    media = duracion(total / len(cerrados)) if cerrados else "—"
    cabecera = f"""<h1>Incidentes</h1>
<div class="datos fila">{dato("En curso", str(len(abiertos)), "alerta" if abiertos else "")}
{dato("Resueltos", str(len(cerrados)))}{dato("Duración media", media)}</div>"""
    cuerpo = lista_incidentes(v, lista) if lista else '<p class="suave">Ningún incidente registrado.</p>'
    return pagina(v, "Incidentes", cabecera + cuerpo, refresco=60)


# --- detalle de una app --------------------------------------------------------

def detalle_app(v: Vista, app: App, periodo: str) -> str:
    nombre_periodo, segundos, formato_hora = PERIODOS[periodo]
    ahora = int(time.time())
    estado = v.monitor.estado_app(app)
    disp = {k: v.almacen.disponibilidad([app.id], ahora - s)[app.id]
            for k, s in (("24 h", 86400), ("7 días", 7 * 86400), ("30 días", 30 * 86400),
                         ("90 días", 90 * 86400))}
    barras = graficos.barras_dias(v.almacen.por_dias([app.id], 90)[app.id],
                                  f"Disponibilidad diaria de {app.nombre}")

    acciones = ""
    if v.admin:
        acciones = (f'<div class="acciones">'
                    f'<a class="boton" href="{url_app(app)}/nueva">Añadir comprobación</a>'
                    f'<a class="boton secundario" href="{url_app(app)}/editar">Editar</a>'
                    + boton_post(v, f"{url_app(app)}/alternar",
                                 "Desactivar" if app.activa else "Activar")
                    + f'<a class="boton peligro" href="{url_app(app)}/borrar">Borrar</a></div>')
    selector = "".join(
        f'<a href="?periodo={k}" class="{"activo" if k == periodo else ""}">{e(n)}</a>'
        for k, (n, _, _) in PERIODOS.items())
    descripcion = f'<p class="descripcion">{e(app.descripcion)}</p>' if app.descripcion else ""

    tarjetas = [tarjeta_comprobacion(v, app, c, periodo, segundos, formato_hora)
                for c in app.comprobaciones]
    if not tarjetas:
        tarjetas = ['<p class="suave">Esta app aún no tiene comprobaciones.</p>']

    claves = [c.clave for c in app.comprobaciones]
    historial = v.almacen.incidentes(claves, limite=20)
    lista = lista_incidentes(v, historial) if historial else '<p class="suave">Ningún incidente registrado.</p>'

    cuerpo = f"""<p class="migas"><a href="/">Panel</a> · {e(app.grupo)}</p>
<div class="cabeza-app"><div><h1>{e(app.nombre)} {pastilla(estado)}</h1>{descripcion}</div>{acciones}</div>
{avisos(v)}
<section class="bloque">
<div class="datos fila">{"".join(dato(f"Disponibilidad {k}", porcentaje(r)) for k, r in disp.items())}</div>
<h3 class="subtitulo">Últimos 90 días</h3>{barras}
</section>
<div class="titulo-seccion"><h2>Comprobaciones</h2><nav class="selector" aria-label="Periodo">{selector}</nav></div>
{"".join(tarjetas)}
<section class="grupo"><h2>Incidentes</h2>{lista}</section>"""
    return pagina(v, app.nombre, cuerpo, refresco=None if v.admin else 60)


def tarjeta_comprobacion(v: Vista, app: App, c: Comprobacion, periodo: str,
                         segundos: int, formato_hora: str) -> str:
    tipo = TIPOS[c.tipo]
    ahora = int(time.time())
    estado = v.monitor.estado_comprobacion(c, app.activa)
    s = v.monitor.seguimiento(c.clave)

    linea = ""
    if s and s.comprobado:
        desde = "caída desde" if s.en_fallo else "funciona desde"
        linea = (f'<p class="detalle">{e(s.resultado.detalle)}'
                 f'<span class="suave"> · {desde} hace {duracion(ahora - s.desde)}</span></p>')
        if s.fallos_seguidos and not s.en_fallo:
            veces = "1 vez" if s.fallos_seguidos == 1 else f"{s.fallos_seguidos} veces seguidas"
            linea += (f'<p class="suave">Ha fallado {veces}; '
                      'se dará por caída si sigue fallando.</p>')

    disp = {k: v.almacen.disponibilidad([c.clave], ahora - d)[c.clave]
            for k, d in (("24 h", 86400), ("7 días", 7 * 86400), ("30 días", 30 * 86400))}
    datos = [dato(f"Disponibilidad {k}", porcentaje(r)) for k, r in disp.items()]

    grafica = ""
    if tipo.mide_latencia:
        resumen = v.almacen.resumen_latencia(c.clave, ahora - min(segundos, 7 * 86400))
        if resumen:
            datos += [dato("Respuesta media", ms(resumen["media"])),
                      dato("p95", ms(resumen["p95"])), dato("Máxima", ms(resumen["max"]))]
        grafica = graficos.grafica_latencia(
            v.almacen.latencias(c.clave, ahora - segundos), formato_hora,
            f"hace {PERIODOS[periodo][0]}")

    tecnico = ""
    acciones = ""
    if v.admin:
        filas = [("Vigila", tipo.objetivo(c.opciones))]
        if s:
            filas += list(s.resultado.datos.items())
        tecnico = '<dl class="tecnico">' + "".join(
            f"<dt>{e(k)}</dt><dd>{e(val)}</dd>" for k, val in filas) + "</dl>"
        fallos = v.almacen.fallos_recientes(c.clave, 5)
        if fallos:
            tecnico += ('<details><summary>Últimos fallos</summary><ul class="fallos">'
                        + "".join(f"<li>{fecha_hora(ts)} · {e(d)}</li>" for ts, d in fallos)
                        + "</ul></details>")
        acciones = (f'<div class="acciones mini">'
                    f'<a class="boton secundario" href="{url_comprobacion(c)}/editar">Editar</a>'
                    + boton_post(v, f"{url_comprobacion(c)}/alternar",
                                 "Desactivar" if c.activa else "Activar")
                    + f'<a class="boton peligro" href="{url_comprobacion(c)}/borrar">Borrar</a></div>')

    return f"""<article class="comprobacion {estado}">
<div class="tarjeta-cabeza"><div><h3>{e(c.nombre)}</h3><p class="suave">{e(tipo.titulo)}</p></div>
{pastilla(estado)}</div>
{linea}<div class="datos fila">{"".join(datos)}</div>
{grafica}{tecnico}{acciones}</article>"""


# --- entrar --------------------------------------------------------------------

def entrar(v: Vista, error: str = "") -> str:
    aviso = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
    cuerpo = f"""<section class="formulario estrecho"><h1>Entrar</h1>{aviso}
<form method="post" action="/entrar">
<input type="text" name="usuario" value="admin" autocomplete="username" hidden>
<label><span>Clave de administración</span>
<input type="password" name="clave" autocomplete="current-password" required autofocus></label>
<button>Entrar</button></form></section>"""
    return pagina(v, "Entrar", cuerpo)


# --- formularios ---------------------------------------------------------------

def _entrada(nombre: str, etiqueta: str, valor: str = "", ayuda: str = "",
             obligatorio: bool = False, tipo: str = "text", extra: str = "") -> str:
    requerido = " required" if obligatorio else ""
    ayuda_html = f"<small>{e(ayuda)}</small>" if ayuda else ""
    return (f'<label><span>{e(etiqueta)}</span><input type="{tipo}" name="{e(nombre)}" '
            f'value="{e(valor)}"{requerido}{extra}>{ayuda_html}</label>')


def _casilla(nombre: str, etiqueta: str, marcada: bool) -> str:
    return (f'<label class="casilla"><input type="checkbox" name="{e(nombre)}"'
            f'{" checked" if marcada else ""}><span>{e(etiqueta)}</span></label>')


def _errores(errores: list[str]) -> str:
    return "".join(f'<p class="error" role="alert">{e(x)}</p>' for x in errores)


def _lista_grupos(v: Vista) -> str:
    grupos = sorted({*v.config.general.grupos, *(a.grupo for a in v.config.apps)})
    return ('<datalist id="grupos">' + "".join(f'<option value="{e(g)}">' for g in grupos)
            + "</datalist>")


def form_pagina(v: Vista, valores: dict, errores: list[str]) -> str:
    cuerpo = f"""<section class="formulario"><h1>Añadir una página web</h1>
<p class="suave">Se comprobará que responde con un código 2xx o 3xx. Para más opciones (códigos
concretos, texto esperado), edítala después de crearla.</p>{_errores(errores)}
<form method="post" action="/nueva-pagina">{campo_csrf(v)}
{_entrada("nombre", "Nombre", valores.get("nombre", ""), "Ejemplo: Mi portfolio", True)}
{_entrada("url", "URL", valores.get("url", ""), "https://ejemplo.com", True, "url")}
{_entrada("grupo", "Grupo", valores.get("grupo", "Webs"), extra=' list="grupos"')}
{_entrada("contiene", "Texto que debe aparecer (opcional)", valores.get("contiene", ""))}
{_lista_grupos(v)}
<div class="acciones"><button>Añadir</button><a class="boton secundario" href="/">Cancelar</a></div>
</form></section>"""
    return pagina(v, "Añadir página", cuerpo)


def form_app(v: Vista, valores: dict, errores: list[str], app: App | None = None) -> str:
    accion = f"{url_app(app)}/editar" if app else "/nueva-app"
    titulo = f"Editar {app.nombre}" if app else "Añadir una app"
    explicacion = "" if app else (
        '<p class="suave">Una app agrupa varias comprobaciones: su web, sus contenedores, '
        'su base de datos… Después de crearla podrás añadirlas.</p>')
    activa = _casilla("activa", "Vigilar esta app", valores.get("activa", True)) if app else ""
    cuerpo = f"""<section class="formulario"><h1>{e(titulo)}</h1>{explicacion}{_errores(errores)}
<form method="post" action="{e(accion)}">{campo_csrf(v)}
{_entrada("nombre", "Nombre", valores.get("nombre", ""), obligatorio=True)}
{_entrada("grupo", "Grupo", valores.get("grupo", "Aplicaciones"), extra=' list="grupos"')}
{_entrada("descripcion", "Descripción (opcional)", valores.get("descripcion", ""))}
{activa}{_lista_grupos(v)}
<div class="acciones"><button>{"Guardar" if app else "Crear"}</button>
<a class="boton secundario" href="{url_app(app) if app else "/"}">Cancelar</a></div>
</form></section>"""
    return pagina(v, titulo, cuerpo)


def elegir_tipo(v: Vista, app: App) -> str:
    opciones = "".join(
        f'<a class="opcion" href="{url_app(app)}/nueva?tipo={q(t.nombre)}">'
        f'<b>{e(t.titulo)}</b><span>{e(t.descripcion)}</span></a>'
        for t in TIPOS.values())
    cuerpo = f"""<p class="migas"><a href="{url_app(app)}">{e(app.nombre)}</a></p>
<section class="formulario"><h1>¿Qué quieres comprobar?</h1>
<div class="opciones">{opciones}</div></section>"""
    return pagina(v, "Añadir comprobación", cuerpo)


def form_comprobacion(v: Vista, app: App, tipo: Tipo, valores: dict, errores: list[str],
                      original: Comprobacion | None = None) -> str:
    if original:
        accion = f"{url_comprobacion(original)}/editar"
        titulo = f"Editar «{original.nombre}»"
    else:
        accion = f"{url_app(app)}/nueva?tipo={q(tipo.nombre)}"
        titulo = tipo.titulo
    campos = [_entrada("nombre", "Nombre", valores.get("nombre", ""),
                       "Para distinguirla dentro de la app. Ejemplo: web, contenedores")]
    for campo in tipo.campos:
        clave = f"o_{campo.nombre}"
        valor = valores.get(clave, campo.defecto)
        if campo.clase == "booleano":
            campos.append(_casilla(clave, campo.etiqueta, bool(valor)))
        else:
            campos.append(_entrada(clave, campo.etiqueta, campo.a_formulario(valor), campo.ayuda,
                                   campo.obligatorio,
                                   "number" if campo.clase == "entero" else "text"))
    if original:
        campos.append(_casilla("activa", "Vigilar esta comprobación", valores.get("activa", True)))
    cuerpo = f"""<p class="migas"><a href="{url_app(app)}">{e(app.nombre)}</a></p>
<section class="formulario"><h1>{e(titulo)}</h1><p class="suave">{e(tipo.descripcion)}</p>
{_errores(errores)}
<form method="post" action="{e(accion)}">{campo_csrf(v)}{"".join(campos)}
<div class="acciones"><button>{"Guardar" if original else "Añadir"}</button>
<a class="boton secundario" href="{url_app(app)}">Cancelar</a></div>
</form></section>"""
    return pagina(v, titulo, cuerpo)


def confirmar_borrado(v: Vista, que: str, accion: str, volver: str) -> str:
    cuerpo = f"""<section class="formulario estrecho"><h1>¿Borrar {e(que)}?</h1>
<p>Se deja de vigilar y su configuración se elimina. El historial ya guardado se conserva
hasta que caduque.</p>
<div class="acciones">{boton_post(v, accion, "Borrar", "peligro")}
<a class="boton secundario" href="{e(volver)}">Cancelar</a></div></section>"""
    return pagina(v, "Borrar", cuerpo)


def descubrir(v: Vista, candidatos: list[dict], error: str = "") -> str:
    if error:
        contenido = f'<p class="aviso">{e(error)}</p>'
    elif not candidatos:
        contenido = '<p class="suave">Todos los contenedores en marcha ya están vigilados.</p>'
    else:
        filas = []
        for cand in candidatos:
            campos = (f'<input type="hidden" name="{e(cand["campo"])}" value="{e(cand["valor"])}">'
                      f'{campo_csrf(v)}')
            filas.append(f"""<li><div><b>{e(cand["nombre"])}</b>
<p class="suave">{e(cand["descripcion"])}</p></div>
<form method="post" action="/descubrir">{campos}<button>Vigilar</button></form></li>""")
        contenido = f'<ul class="candidatos">{"".join(filas)}</ul>'
    cuerpo = f"""<section class="formulario"><h1>Descubrir contenedores</h1>
<p class="suave">Contenedores de Docker en marcha que no vigila ninguna app. «Vigilar» crea una
app que comprueba que todos sus contenedores estén en marcha y sanos; después puedes añadirle
su página web.</p>{contenido}</section>"""
    return pagina(v, "Descubrir", cuerpo)


def error(v: Vista, codigo: int, mensaje: str) -> str:
    return pagina(v, str(codigo), f'<section class="vacio"><h1>{e(mensaje)}</h1>'
                                  '<p><a href="/">Volver al panel</a></p></section>')
