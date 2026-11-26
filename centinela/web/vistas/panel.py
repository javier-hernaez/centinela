"""El panel principal y la lista de incidentes."""

from __future__ import annotations

import time
from html import escape as e

from ...almacen import GLOBAL
from ...config import App
from ...tipos import TIPOS
from ..diagnostico import diagnosticar
from ..formato import duracion, hace, ms, porcentaje
from .base import (GRAVEDAD, ICONOS, SIN_INCIDENTES, Vista, avisos, barras, dato, icono,
                   lista_incidentes, lista_servicios, pagina, pastilla, series_barras, url_app)
from .maquina import widget_servidor, widget_vigilancia


def latencia_media_24h(v: Vista, app: App) -> float | None:
    medias = []
    desde = int(time.time()) - 86400
    for c in app.vigiladas:
        if TIPOS[c.tipo].mide_latencia:
            r = v.almacen.resumen_latencia(c.clave, desde)
            if r:
                medias.append(r["media"])
    return sum(medias) / len(medias) if medias else None


def caja_pistas(pistas) -> str:
    if not pistas:
        return ""
    items = "".join(f'<li class="{p.nivel}"><b>{e(p.titulo)}</b><p>{e(p.texto)}</p></li>'
                    for p in pistas)
    return (f'<section class="pistas" aria-labelledby="pistas-titulo">'
            f'<h2 id="pistas-titulo">Qué está pasando</h2><ul>{items}</ul></section>')


def leyenda(v: Vista) -> str:
    g = v.config.general
    n = g.fallos_para_alerta
    filas = [
        ("ok", "Funciona", "la última comprobación fue bien."),
        ("aviso", "Ha fallado", f"falló la última vez, pero aún no se da por caída (hacen falta {n} "
                                "fallos seguidos). Puede ser un fallo suelto."),
        ("fallo", "Caída", f"ha fallado {n} veces seguidas o más. Se abre un incidente que sigue "
                           "abierto hasta que vuelva a funcionar."),
        ("arrancando", "Arrancando…", f"el servidor se encendió hace menos de "
                                      f"{duracion(g.gracia_arranque)} y esto aún no responde; se "
                                      "le da tiempo antes de darlo por caído."),
        ("desactivada", "Desactivada", "está configurada, pero no se comprueba."),
    ]
    estados = "".join(f'<li>{icono(k)}<b>{e(t)}</b>: {e(x)}</li>' for k, t, x in filas)
    return f"""<details class="leyenda"><summary>Cómo leer este panel</summary>
<ul class="leyenda-estados">{estados}</ul>
<p><b>Barras</b>: cada una es una hora de las últimas 24 horas (pasa el ratón por encima para ver
cuál). Verde: ha funcionado el 99,9 % del tiempo o más; amarillo: entre el 99 y el 99,9 %; rojo:
menos del 99 %; gris: sin datos, porque nadie comprobaba (el servidor estaba apagado o Centinela
parado).</p>
<p><b>Disponibilidad</b>: qué parte de las comprobaciones salió bien en ese periodo. Solo cuenta
el tiempo vigilado: las horas con el servidor apagado no suman ni restan.</p>
<p><b>Respuesta</b>: lo que tarda en contestar una página o un puerto. La media dice cómo va
normalmente; el p95 es el valor por debajo del cual quedan el 95 % de las respuestas, así que
muestra los momentos lentos sin dejarse engañar por un pico suelto.</p></details>"""


def panel(v: Vista) -> str:
    config = v.config
    ahora = int(time.time())
    instantanea = v.monitor.instantanea()
    vigiladas = config.vigiladas()
    apps_ids = [a.id for a in config.apps]
    series = series_barras(v, apps_ids, "24h")
    disp_24 = v.almacen.disponibilidad([GLOBAL, *apps_ids], ahora - 86400)
    disp_30 = v.almacen.disponibilidad([GLOBAL, *apps_ids], ahora - 30 * 86400)
    abiertos = v.almacen.incidentes(limite=200, solo_abiertos=True)

    if not config.apps:
        return pagina(v, "Panel", avisos(v) + panel_vacio(v))

    fallan = instantanea["fallan"]
    n_apps = sum(1 for a in config.apps if a.vigiladas)
    arrancando = [c for c in vigiladas if v.monitor.estado_comprobacion(c) == "arrancando"]
    if fallan:
        n = len(fallan)
        titular = ("fallo", "1 comprobación caída" if n == 1 else f"{n} comprobaciones caídas",
                   ", ".join(fallan))
    elif v.monitor.caducado():
        titular = ("fallo", "El monitor no está comprobando", "; ".join(instantanea["avisos"]))
    elif arrancando:
        titular = ("arrancando", "El servidor está arrancando",
                   f"{len(arrancando)} de {len(vigiladas)} comprobaciones aún no responden.")
    else:
        titular = ("ok", "Todo funciona",
                   f"Las {len(vigiladas)} comprobaciones de {n_apps} apps responden bien."
                   if len(vigiladas) != 1 else "La única comprobación responde bien.")
    ultima = v.monitor.ultima_ronda
    contexto = (f"Centinela lo comprueba todo cada {config.general.intervalo:g} s"
                + (f"; la última vez, {hace(ultima)}." if ultima else "."))
    actualizar = '<a class="actualizar" href="/">Actualizar</a>'

    resumen = f"""<section class="titular {titular[0]}">
<div class="titular-texto">{icono(titular[0])}<div><h1>{e(titular[1])}</h1><p>{e(titular[2])}</p>
<p class="contexto">{e(contexto)} {actualizar}</p></div></div>
<div class="datos">
{dato("Disponibilidad 24 h", porcentaje(disp_24.get(GLOBAL)))}
{dato("Disponibilidad 30 días", porcentaje(disp_30.get(GLOBAL)))}
{dato("Incidentes abiertos", str(len(abiertos)), "alerta" if abiertos else "")}
</div></section>"""

    widgets = (f'<section class="grupo"><h2>Servidor y vigilancia</h2><div class="rejilla">'
               f'{widget_servidor(v)}{widget_vigilancia(v)}</div></section>')

    grupos = []
    for grupo, apps in config.por_grupo():
        tarjetas = []
        estados = {a.id: v.monitor.estado_app(a) for a in apps}
        # Lo que falla va primero: es lo que se viene a buscar.
        for app in sorted(apps, key=lambda a: GRAVEDAD.get(estados[a.id], len(GRAVEDAD))):
            estado = estados[app.id]
            latencia = latencia_media_24h(v, app)
            extra = f" · respuesta media {ms(latencia)}" if latencia is not None else ""
            descripcion = f'<p class="descripcion">{e(app.descripcion)}</p>' if app.descripcion else ""
            tarjetas.append(f"""<a class="tarjeta {estado}" href="{url_app(app)}">
<div class="tarjeta-cabeza"><h3>{e(app.nombre)}</h3>{pastilla(estado)}</div>
{descripcion}{lista_servicios(v, app)}
{barras(series[app.id], "24h", app.nombre)}
<p class="pie-tarjeta"><span>Disponible en 24 h: <b>{porcentaje(disp_24.get(app.id))}</b></span>
<span>{extra.removeprefix(" · ")}</span></p>
</a>""")
        grupos.append(f'<section class="grupo"><h2>{e(grupo)}</h2>'
                      f'<div class="rejilla">{"".join(tarjetas)}</div></section>')

    en_curso = (f'<section class="grupo"><h2>Incidentes en curso</h2>'
                f'{lista_incidentes(v, abiertos)}</section>' if abiertos else "")
    pistas = caja_pistas(diagnosticar(v.monitor, v.sistema))
    return pagina(v, f"{ICONOS[titular[0]]} {titular[1]}",
                  avisos(v) + resumen + aviso_sin_clave(v) + pistas + en_curso
                  + "".join(grupos) + widgets + leyenda(v), refresco=30, seccion="panel")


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


def incidentes(v: Vista) -> str:
    abiertos = v.almacen.incidentes(limite=200, solo_abiertos=True)
    g = v.config.general
    cabecera = f"""<h1>Incidentes en curso</h1>
<p class="intro">Un incidente se abre cuando una comprobación falla {g.fallos_para_alerta} veces
seguidas, y se cierra solo en cuanto vuelve a funcionar. Aquí solo aparecen los que siguen
abiertos.</p>
<div class="datos fila">{dato("En curso", str(len(abiertos)), "alerta" if abiertos else "")}</div>"""
    cuerpo = lista_incidentes(v, abiertos) if abiertos else SIN_INCIDENTES
    return pagina(v, "Incidentes", cabecera + cuerpo, refresco=60, seccion="incidentes")
