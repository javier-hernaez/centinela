"""Detalle de una app y de cada una de sus comprobaciones."""

from __future__ import annotations

import time
from html import escape as e

from ...config import App, Comprobacion
from ...explicaciones import como_avisar, cuando_se_da_por_caida, explicar, que_se_comprueba
from ...tipos import TIPOS
from .. import graficos
from ..formato import duracion, fecha_hora, hace, ms, porcentaje
from .base import (PERIODOS, Vista, avisos, barras, boton_post, dato, estado_visible, icono,
                   lista_incidentes, lista_servicios, pagina, pastilla, resumen_comprobacion,
                   series_barras, ultimos, url_app, url_comprobacion)


# Lo que se puede dejar una app en mantenimiento desde la web: minutos → texto del botón.
PAUSAS = {30: "30 min", 120: "2 h", 720: "12 h"}


def caja_mantenimiento(v: Vista, app: App) -> str:
    if not v.admin or not app.activa:
        return ""
    hasta = v.almacen.pausas(int(time.time())).get(app.id)
    accion = f"{url_app(app)}/mantenimiento"
    if hasta:
        return (f'<div class="aviso mantenimiento"><p>En mantenimiento hasta el {fecha_hora(hasta)}: '
                f'lo que falle no abre incidentes.</p>'
                + boton_post(v, accion, "Terminar ya", campos={"minutos": "0"}) + "</div>")
    botones = "".join(boton_post(v, accion, texto, campos={"minutos": str(minutos)})
                      for minutos, texto in PAUSAS.items())
    return (f'<div class="mantenimiento"><span class="suave">Poner en mantenimiento:</span>'
            f'{botones}</div>')


def detalle_app(v: Vista, app: App, periodo: str) -> str:
    _, segundos, formato_hora = PERIODOS[periodo]
    ahora = int(time.time())
    estado = v.monitor.estado_app(app)
    disp = {k: v.almacen.disponibilidad([app.id], ahora - s)[app.id]
            for k, s in (("24 h", 86400), ("7 días", 7 * 86400), ("30 días", 30 * 86400),
                         ("90 días", 90 * 86400))}
    grafica_barras = barras(series_barras(v, [app.id], periodo)[app.id], periodo, app.nombre,
                            resumen=True)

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
    abiertos = v.almacen.incidentes(claves, limite=200, solo_abiertos=True)
    en_curso = (f'<section class="grupo"><h2>Incidentes en curso</h2>'
                f'{lista_incidentes(v, abiertos, explicar_fallo=False)}</section>' if abiertos else "")

    cuerpo = f"""<p class="migas"><a href="/">Panel</a> · {e(app.grupo)}</p>
<div class="cabeza-app"><div><h1>{e(app.nombre)} {pastilla(estado)}</h1>{descripcion}</div>{acciones}</div>
{avisos(v)}{caja_mantenimiento(v, app)}
<section class="bloque">
{lista_servicios(v, app)}
<div class="datos fila">{"".join(dato(f"Disponibilidad {k}", porcentaje(r)) for k, r in disp.items())}</div>
<div class="titulo-seccion"><h3 class="subtitulo">{e(ultimos(periodo))}</h3>
<nav class="selector" aria-label="Periodo">{selector}</nav></div>{grafica_barras}
</section>
{en_curso}
<h2>Comprobaciones</h2>
<p class="intro">{e(cuando_se_da_por_caida(v.config.general))}</p>
{"".join(tarjetas)}"""
    return pagina(v, app.nombre, cuerpo, refresco=None if v.admin else 60, seccion="panel")


def caja_explicacion(v: Vista, c: Comprobacion, estado: str) -> str:
    s = v.monitor.seguimiento(c.clave)
    if s is None or estado not in ("fallo", "aviso", "arrancando", "mantenimiento"):
        return ""
    x = explicar(c, s.resultado.detalle)
    titulo = {"fallo": "Qué significa", "aviso": "Qué significa este fallo",
              "arrancando": "Qué significa (si no se arregla solo al terminar de arrancar)",
              "mantenimiento": "Qué significa"}[estado]
    partes = [f'<h4>{titulo}</h4><p>{e(x.significa)}</p>']
    if v.admin and x.hacer:
        partes.append('<h4>Qué puedes hacer</h4><ul>'
                      + "".join(f"<li>{e(h)}</li>" for h in x.hacer) + "</ul>")
    clase = "fallo" if estado == "fallo" else "aviso"
    return f'<div class="explicacion {clase}">{"".join(partes)}</div>'


def tarjeta_comprobacion(v: Vista, app: App, c: Comprobacion, periodo: str,
                         segundos: int, formato_hora: str) -> str:
    tipo = TIPOS[c.tipo]
    ahora = int(time.time())
    estado = estado_visible(v, c, app.activa)
    s = v.monitor.seguimiento(c.clave)

    linea = f'<p class="detalle">{icono(estado)} {e(resumen_comprobacion(v, c, estado))}</p>'
    if s and s.comprobado and estado == "ok":
        linea += (f'<p class="suave">Sin fallos desde hace {duracion(ahora - s.desde)}'
                  f' · comprobada {hace(s.comprobado)}</p>')

    disp = {k: v.almacen.disponibilidad([c.clave], ahora - d)[c.clave]
            for k, d in (("24 h", 86400), ("7 días", 7 * 86400), ("30 días", 30 * 86400))}
    datos = [dato(f"Disponibilidad {k}", porcentaje(r)) for k, r in disp.items()]

    grafica = ""
    if tipo.mide_latencia:
        resumen = v.almacen.resumen_latencia(c.clave, ahora - min(segundos, 7 * 86400))
        if resumen:
            datos += [dato("Respuesta media", ms(resumen["media"])),
                      dato("p95", ms(resumen["p95"])), dato("Máxima", ms(resumen["max"]))]
        grafica = (f'<h4 class="subtitulo">Tiempo de respuesta ({e(ultimos(periodo).lower())})</h4>'
                   + graficos.grafica_latencia(
                       v.almacen.latencias(c.clave, ahora - segundos), formato_hora,
                       f"hace {PERIODOS[periodo][0]}"))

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
        if avisar := como_avisar(c, v.config.general):
            tecnico += ('<details><summary>Cómo avisar desde la tarea</summary>'
                        '<p class="suave">Cambia «mi-tarea» por la orden que se ejecuta. Desde otra máquina, '
                        'usa la dirección pública de Centinela.</p>'
                        + "".join(f"<pre><code>{e(o)}</code></pre>" for o in avisar) + "</details>")
        ordenes = explicar(c, "").ordenes
        if ordenes:
            tecnico += ('<details><summary>Para investigar en el servidor</summary>'
                        '<p class="suave">Órdenes para ver el estado y los registros:</p>'
                        + "".join(f"<pre><code>{e(o)}</code></pre>" for o in ordenes)
                        + "</details>")
        acciones = (f'<div class="acciones mini">'
                    f'<a class="boton secundario" href="{url_comprobacion(c)}/editar">Editar</a>'
                    + boton_post(v, f"{url_comprobacion(c)}/alternar",
                                 "Desactivar" if c.activa else "Activar")
                    + f'<a class="boton peligro" href="{url_comprobacion(c)}/borrar">Borrar</a></div>')

    return f"""<article class="comprobacion {estado}">
<div class="tarjeta-cabeza"><div><h3>{e(c.nombre)}</h3><p class="suave">{e(tipo.titulo)}</p></div>
{pastilla(estado)}</div>
{linea}<p class="que">{e(que_se_comprueba(c, v.config.general))}</p>
{caja_explicacion(v, c, estado)}<div class="datos fila">{"".join(datos)}</div>
{grafica}{tecnico}{acciones}</article>"""
