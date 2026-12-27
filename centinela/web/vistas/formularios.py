"""Entrar y los formularios para añadir, editar y borrar."""

from __future__ import annotations

from html import escape as e

from ...config import App, Comprobacion
from ...tipos import TIPOS, Tipo
from .base import Vista, boton_post, campo_csrf, pagina, q, url_app, url_comprobacion


def entrar(v: Vista, error: str = "", por_timon: bool = False) -> str:
    aviso = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
    if por_timon:
        return pagina(v, "Entrar", f'<section class="formulario estrecho"><h1>Entrar</h1>{aviso}'
                                   f'<p>Desde fuera del servidor se entra a través de Timón.</p>{_enlace_timon(v)}</section>')
    cuerpo = f"""<section class="formulario estrecho"><h1>Entrar</h1>{aviso}
<form method="post" action="/entrar">
<input type="text" name="usuario" value="admin" autocomplete="username" hidden>
<label><span>Clave de administración</span>
<input type="password" name="clave" autocomplete="current-password" required autofocus></label>
<button>Entrar</button></form></section>"""
    return pagina(v, "Entrar", cuerpo)


def _enlace_timon(v: Vista) -> str:
    timon = v.config.general.timon
    return f'<p><a class="boton" href="{e(timon)}/abrir/centinela">Entrar con Timón</a></p>' if timon else ""


def adentro() -> str:
    """Paso al panel tras abrir una sesión desde otra web. La cookie es SameSite=Strict: si se
    redirigiera, el navegador no la mandaría y volvería a salir la entrada."""
    return ('<!doctype html><html lang="es"><head><meta charset="utf-8">'
            '<meta name="color-scheme" content="light dark">'
            '<meta http-equiv="refresh" content="0;url=/"><title>Centinela</title></head>'
            '<body><a href="/">Entrar en Centinela</a></body></html>')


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
{_entrada("mantenimiento", "Mantenimiento previsto (opcional)", valores.get("mantenimiento", ""),
          "Ratos en los que un fallo no cuenta, separados por comas. Ejemplo: 04:00-04:30, dom 06:00-08:00")}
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
