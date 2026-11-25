"""Páginas HTML del panel.

Quien no ha entrado con la clave (si el panel es público) ve el estado, las
estadísticas y los incidentes, pero no qué se vigila exactamente (URL,
contenedores, unidades), ni los datos técnicos de cada comprobación, ni las
órdenes para investigar en el servidor.
"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass
from functools import cached_property
from html import escape as e

from .. import __version__, sistema
from ..almacen import GLOBAL, Parada
from ..config import App, Comprobacion
from ..explicaciones import cuando_se_da_por_caida, explicar, que_se_comprueba
from ..monitor import Monitor
from ..tipos import TIPOS, Tipo
from . import graficos
from .diagnostico import diagnosticar
from .formato import duracion, fecha_hora, hace, ms, porcentaje

PERIODOS = {"24h": ("24 horas", 86400, "%H:%M"),
            "7d": ("7 días", 7 * 86400, "%d/%m %H:%M"),
            "30d": ("30 días", 30 * 86400, "%d/%m")}
# Barras de disponibilidad de cada periodo: (número de barras, horas por barra);
# 0 horas por barra quiere decir una barra por día natural.
BARRAS = {"24h": (24, 1), "7d": (42, 4), "30d": (30, 0)}

ETIQUETAS = {"ok": "Funciona", "fallo": "Caída", "pendiente": "Comprobando…",
             "arrancando": "Arrancando…", "aviso": "Ha fallado",
             "desactivada": "Desactivada", "vacia": "Sin comprobaciones"}
# Símbolo de cada estado: el color no debe ser lo único que lo distinga.
ICONOS = {"ok": "✓", "fallo": "✕", "aviso": "!", "arrancando": "…", "pendiente": "…",
          "desactivada": "–", "vacia": "–"}
GRAVEDAD = {"fallo": 0, "arrancando": 1}
DIAS_PARADAS = 7
MAX_PARADAS = 20
CAUSAS = {
    "apagado": "El servidor estuvo apagado o reiniciándose (por ejemplo, por un corte de luz).",
    "centinela": "El servidor siguió encendido, pero Centinela estaba parado.",
    "desconocida": ("Nadie estaba comprobando: el servidor estuvo apagado o Centinela parado "
                    "(de antes de que Centinela empezara a apuntar sus arranques)."),
}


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

    @cached_property
    def sistema(self) -> sistema.Sistema:
        return sistema.leer(self.monitor.rutas.datos)


def q(texto: str) -> str:
    return urllib.parse.quote(texto, safe="")


def url_app(app: App) -> str:
    return f"/app/{q(app.id)}"


def url_comprobacion(c: Comprobacion) -> str:
    return f"/app/{q(c.app_id)}/c/{q(c.nombre)}"


# --- piezas comunes ------------------------------------------------------------

SECCIONES = (("panel", "/", "Panel"), ("servidor", "/servidor", "Servidor"),
             ("incidentes", "/incidentes", "Incidentes"))


def pagina(v: Vista, titulo: str, cuerpo: str, refresco: int | None = None,
           seccion: str = "") -> str:
    meta = f'<meta http-equiv="refresh" content="{refresco}">' if refresco else ""
    pestanas = ""
    if v.admin or v.config.general.panel_publico:
        abiertos = len(v.almacen.incidentes(limite=200, solo_abiertos=True))
        enlaces = []
        for clave, href, texto in SECCIONES:
            actual = ' aria-current="page"' if clave == seccion else ""
            insignia = (f' <span class="insignia" aria-label="{abiertos} en curso">{abiertos}</span>'
                        if clave == "incidentes" and abiertos else "")
            enlaces.append(f'<a href="{href}"{actual}>{texto}{insignia}</a>')
        pestanas = f'<nav class="pestanas" aria-label="Secciones">{"".join(enlaces)}</nav>'
    if v.admin:
        cuenta = (f'<details class="menu"><summary>Gestionar</summary><div class="menu-lista">'
                  f'<a href="/nueva-pagina">Añadir página</a><a href="/nueva-app">Añadir app</a>'
                  f'<a href="/descubrir">Descubrir contenedores</a>'
                  f'<form method="post" action="/salir">{campo_csrf(v)}'
                  f'<button class="enlace">Salir</button></form></div></details>')
    elif v.hay_clave:
        cuenta = '<a class="entrar" href="/entrar">Entrar</a>'
    else:
        cuenta = ""
    ultima = v.monitor.ultima_ronda
    pie = f"Última comprobación {hace(ultima)}" if ultima else "Todavía no hay comprobaciones"
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#171a20" media="(prefers-color-scheme: dark)">
{meta}<title>{e(titulo)} · Centinela</title>
<link rel="icon" href="/icono.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/icono-180.png">
<link rel="manifest" href="/manifest.webmanifest">
<meta name="apple-mobile-web-app-title" content="Centinela">
<link rel="stylesheet" href="/estilos.css?v={__version__}">
</head><body>
<header class="cabecera"><div class="contenedor">
<a class="marca" href="/"><img src="/icono.svg" alt="" width="22" height="22">Centinela</a>
{pestanas}{cuenta}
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


def icono(estado: str) -> str:
    return f'<span class="icono {estado}" aria-hidden="true">{ICONOS[estado]}</span>'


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


def series_barras(v: Vista, claves: list[str], periodo: str
                  ) -> dict[str, list[tuple[str, float | None]]]:
    n, horas = BARRAS[periodo]
    if horas:
        return {k: graficos.serie_horas(serie, horas)
                for k, serie in v.almacen.por_horas(claves, n, horas).items()}
    return {k: graficos.serie_dias(serie) for k, serie in v.almacen.por_dias(claves, n).items()}


def ultimos(periodo: str) -> str:
    texto = PERIODOS[periodo][0]
    return f"Últimas {texto}" if texto.endswith("horas") else f"Últimos {texto}"


def barras(serie, periodo: str, nombre: str, resumen: bool = False) -> str:
    grafica = graficos.barras(serie, f"Disponibilidad de {nombre}: {ultimos(periodo).lower()}",
                              f"hace {PERIODOS[periodo][0]}")
    texto = resumen_barras(serie, periodo, completo=resumen)
    return grafica + (f'<p class="resumen-barras">{e(texto)}</p>' if texto else "")


def resumen_barras(serie, periodo: str, completo: bool) -> str:
    """Los tramos con fallos, en texto. Con `completo`, también si no hubo ninguno."""
    malos = [(t, r) for t, r in serie if r is not None and r < 0.999]
    vacios = sum(1 for _, r in serie if r is None)
    if not malos:
        if not completo:
            return ""
        texto = f"Sin fallos en {ultimos(periodo).lower()}"
    else:
        partes = [f"{t} ({porcentaje(r)})" for t, r in reversed(malos)]
        extra = f" y {len(partes) - 3} más" if len(partes) > 3 else ""
        texto = "Con fallos: " + "; ".join(partes[:3]) + extra
    if completo and vacios:
        texto += f". {vacios} {'tramo' if vacios == 1 else 'tramos'} sin datos (nadie comprobaba)"
    return texto + "."


# --- estado de cada comprobación, en palabras ----------------------------------

def estado_visible(v: Vista, c: Comprobacion, app_activa: bool = True) -> str:
    """Como `estado_comprobacion`, pero distingue «ha fallado, aún sin confirmar»."""
    estado = v.monitor.estado_comprobacion(c, app_activa)
    if estado == "ok":
        s = v.monitor.seguimiento(c.clave)
        if s and s.fallos_seguidos:
            return "aviso"
    return estado


def resumen_comprobacion(v: Vista, c: Comprobacion, estado: str) -> str:
    """Una línea corta: qué le pasa a la comprobación y desde cuándo."""
    s = v.monitor.seguimiento(c.clave)
    if estado == "desactivada":
        return "Desactivada: no se comprueba"
    if estado == "pendiente" or s is None:
        return "Esperando la primera comprobación"
    ahora = time.time()
    detalle = s.resultado.detalle
    if estado == "fallo":
        return f"Caída desde hace {duracion(ahora - s.desde)} · {detalle}"
    if estado == "arrancando":
        return f"Aún no responde ({detalle}); el servidor se acaba de encender"
    if estado == "aviso":
        veces = "1 vez" if s.fallos_seguidos == 1 else f"{s.fallos_seguidos} veces"
        return f"Ha fallado {veces} ({detalle}); aún no se da por caída"
    if TIPOS[c.tipo].mide_latencia and s.resultado.ms:
        detalle += f" en {ms(s.resultado.ms)}"
    return detalle


def lista_servicios(v: Vista, app: App) -> str:
    filas = []
    for c in app.comprobaciones:
        estado = estado_visible(v, c, app.activa)
        filas.append(f'<li class="{estado}">{icono(estado)}<span class="nombre">{e(c.nombre)}</span>'
                     f'<span class="texto">{e(resumen_comprobacion(v, c, estado))}</span></li>')
    if not filas:
        return '<p class="suave">Sin comprobaciones todavía.</p>'
    return f'<ul class="servicios">{"".join(filas)}</ul>'


# --- widgets del servidor y de la vigilancia -----------------------------------

def medidor(fraccion: float | None, nivel: str, etiqueta: str) -> str:
    if fraccion is None:
        return ""
    ancho = max(0.0, min(1.0, fraccion)) * 100
    return (f'<svg class="medidor" viewBox="0 0 100 6" preserveAspectRatio="none" role="img" '
            f'aria-label="{e(etiqueta)}"><rect class="medidor-fondo" width="100" height="6" rx="3"/>'
            f'<rect class="medidor-{nivel}" width="{ancho:.1f}" height="6" rx="3"/></svg>')


def nivel_sistema(si: sistema.Sistema) -> str:
    niveles = {m.nivel for m in si.medidas}
    return "grave" if "grave" in niveles else "aviso" if "aviso" in niveles else "ok"


NIVELES = {"ok": ("ok", "Bien"), "aviso": ("aviso", "Va justo"), "grave": ("fallo", "Problema")}


def encendido(si: sistema.Sistema) -> tuple[str, str]:
    if si.arranque is None:
        return "Encendido desde: desconocido", ""
    return (f"Encendido desde hace {duracion(time.time() - si.arranque)}",
            f"Se encendió el {fecha_hora(si.arranque)}.")


def widget_servidor(v: Vista) -> str:
    si = v.sistema
    clase, texto = NIVELES[nivel_sistema(si)]
    titulo, subtitulo = encendido(si)
    medidas = "".join(
        f'<li title="{e(m.explicacion)}"><div class="medida-cabeza"><span>{e(m.nombre)}</span>'
        f'<b class="{m.nivel}">{e(m.valor)}</b></div>'
        f'{medidor(m.fraccion, m.nivel, f"{m.nombre}: {m.valor}")}</li>'
        for m in si.medidas)
    return f"""<section class="widget">
<div class="widget-cabeza"><h3>Servidor</h3><span class="pastilla {clase}">{texto}</span></div>
<p class="widget-grande">{e(titulo)}</p><p class="suave">{e(subtitulo)} Centinela se ejecuta
en esta misma máquina.</p>
<ul class="medidas">{medidas}</ul>
<a class="mas" href="/servidor">Detalles y paradas del servidor</a></section>"""


def paradas_y_cobertura(v: Vista) -> tuple[list[Parada], float | None]:
    """Paradas de los últimos días y fracción de ese tiempo en que sí se comprobó."""
    ahora = int(time.time())
    g = v.config.general
    desde = ahora - DIAS_PARADAS * 86400
    paradas = v.almacen.paradas(desde, int(max(3 * g.intervalo, 120)))
    primera = v.almacen.primera_ronda()
    if primera is None:
        return paradas, None
    inicio = max(desde, primera)
    total = ahora - inicio
    perdido = sum(max(0, min(p.fin, ahora) - max(p.inicio, inicio)) for p in paradas)
    return paradas, (1 - perdido / total) if total > 0 else None


def comprobaciones(n: int) -> str:
    return "1 comprobación" if n == 1 else f"{n} comprobaciones"


def texto_parada(p: Parada) -> str:
    return f"del {fecha_hora(p.inicio)} al {fecha_hora(p.fin)} ({duracion(p.duracion)})"


def widget_vigilancia(v: Vista) -> str:
    m = v.monitor
    g = v.config.general
    if m.caducado():
        clase, texto = "fallo", "Parada"
    else:
        clase, texto = "ok", "Comprobando"
    ultima = m.ultima_ronda
    titulo = f"Última ronda {hace(ultima)}" if ultima else "Aún no ha hecho ninguna ronda"
    tarda = ""
    if m.duracion_ronda is not None:
        tarda = (f", y cada ronda tarda {ms(m.duracion_ronda * 1000)}" if m.duracion_ronda < 1
                 else f", y cada ronda tarda {m.duracion_ronda:.1f} s".replace(".", ","))
    paradas, cobertura = paradas_y_cobertura(v)
    filas = [f'<li><span>Centinela en marcha desde</span><b>hace {duracion(time.time() - m.iniciado)}</b></li>']
    if cobertura is not None:
        nivel = "ok" if cobertura >= 0.99 else "aviso" if cobertura >= 0.9 else "grave"
        filas.append(
            f'<li title="Parte del tiempo en que Centinela estaba comprobando. En el resto no se '
            f'sabe si las apps funcionaban, y no cuenta para la disponibilidad.">'
            f'<div class="medida-cabeza"><span>Tiempo vigilado ({DIAS_PARADAS} días)</span>'
            f'<b class="{nivel}">{porcentaje(cobertura)}</b></div>'
            f'{medidor(cobertura, nivel, f"Tiempo vigilado: {porcentaje(cobertura)}")}</li>')
    if paradas:
        p = paradas[0]
        ultima_parada = (f'<p class="parada"><b>Última parada:</b> {e(texto_parada(p))}. '
                         f'{e(CAUSAS[p.causa])}</p>')
    else:
        ultima_parada = (f'<p class="parada suave">Sin paradas en los últimos {DIAS_PARADAS} '
                         'días.</p>')
    return f"""<section class="widget">
<div class="widget-cabeza"><h3>Vigilancia</h3><span class="pastilla {clase}">{texto}</span></div>
<p class="widget-grande">{e(titulo)}</p>
<p class="suave">Hace {comprobaciones(len(v.config.vigiladas()))} cada {g.intervalo:g} s{tarda}.</p>
<ul class="medidas">{"".join(filas)}</ul>{ultima_parada}</section>"""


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


# --- panel ---------------------------------------------------------------------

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


def lista_incidentes(v: Vista, incidentes) -> str:
    etiquetas = {c.clave: (a, c) for a in v.config.apps for c in a.comprobaciones}
    filas = []
    for inc in incidentes:
        app, c = etiquetas.get(inc.clave, (None, None))
        nombre = (f'<a href="{url_app(app)}">{e(app.nombre)}</a> · {e(c.nombre)}'
                  if app else e(inc.clave))
        significa = (f'<p class="significa">{e(explicar(c, inc.detalle).significa)}</p>'
                     if c else "")
        filas.append(f"""<li><div class="incidente-cabeza"><span class="pastilla fallo">En curso</span>
<b>{nombre}</b></div>
<p><b>{e(inc.detalle)}</b></p>{significa}
<p class="suave">Desde {fecha_hora(inc.inicio)} · dura ya {duracion(inc.duracion)}</p></li>""")
    return f'<ul class="incidentes">{"".join(filas)}</ul>'


SIN_INCIDENTES = '<p class="suave">Ningún incidente en curso.</p>'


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


# --- servidor ------------------------------------------------------------------

def servidor(v: Vista) -> str:
    si = v.sistema
    m = v.monitor
    titulo, subtitulo = encendido(si)
    clase, texto = NIVELES[nivel_sistema(si)]
    medidas = "".join(
        f'<article class="comprobacion"><div class="medida-cabeza"><h3>{e(x.nombre)}</h3>'
        f'<b class="{x.nivel}">{e(x.valor)}</b></div>'
        f'{medidor(x.fraccion, x.nivel, f"{x.nombre}: {x.valor}")}'
        f'<p class="suave">{e(x.explicacion)}</p></article>'
        for x in si.medidas) or '<p class="suave">No se pueden leer los datos de este sistema.</p>'

    paradas, cobertura = paradas_y_cobertura(v)
    if paradas:
        lista = "".join(
            f'<li><div class="incidente-cabeza"><span class="pastilla resuelto">'
            f'{e(duracion(p.duracion))}</span><b>{e(texto_parada(p))}</b></div>'
            f'<p>{e(CAUSAS[p.causa])}</p></li>' for p in paradas[:MAX_PARADAS])
        lista = f'<ul class="incidentes">{lista}</ul>'
        if len(paradas) > MAX_PARADAS:
            lista += (f'<p class="suave">Y {len(paradas) - MAX_PARADAS} más, más antiguas. '
                      'Tantas paradas seguidas suelen indicar que Centinela se reinicia en '
                      'bucle: mira su registro con journalctl.</p>')
    else:
        lista = f'<p class="suave">Sin paradas en los últimos {DIAS_PARADAS} días.</p>'
    vigilado = (dato(f"Tiempo vigilado ({DIAS_PARADAS} días)", porcentaje(cobertura))
                if cobertura is not None else "")

    cuerpo = f"""<div class="cabeza-app"><div><h1>Servidor {pastilla_nivel(clase, texto)}</h1>
<p class="descripcion">{e(titulo)}. {e(subtitulo)}</p></div></div>
<p class="intro">Centinela se ejecuta en la misma máquina que lo que vigila. Si esta máquina va
justa de memoria, de disco o de CPU, todas las apps lo notan a la vez; por eso conviene mirarla
también.</p>
<div class="datos fila">{dato("Centinela en marcha desde", f"hace {duracion(time.time() - m.iniciado)}")}
{dato("Última ronda", hace(m.ultima_ronda) if m.ultima_ronda else "—")}{vigilado}</div>
<div class="rejilla">{medidas}</div>

<section class="grupo"><h2>Paradas de los últimos {DIAS_PARADAS} días</h2>
<p class="intro">Momentos en que nadie estaba comprobando nada. Durante una parada no se sabe si las
apps funcionaban, así que ese tiempo no cuenta para la disponibilidad y sale en gris en las
barras.</p>{lista}</section>

<section class="grupo"><h2>Si se apaga el servidor, Centinela también</h2>
<p class="intro">Centinela no puede avisar de su propia caída: si la máquina se apaga o se queda sin
internet, el panel deja de responder. Para enterarte también de eso, vigila
<a href="/estado">/estado</a> desde fuera con un servicio externo (UptimeRobot, Better Stack,
Healthchecks…): responde 200 si todo va bien y 503 si algo falla; si no responde, es que el
servidor entero está caído o sin conexión.</p></section>"""
    return pagina(v, "Servidor", cuerpo, refresco=60, seccion="servidor")


def pastilla_nivel(clase: str, texto: str) -> str:
    return f'<span class="pastilla {clase}">{e(texto)}</span>'


# --- detalle de una app --------------------------------------------------------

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
                f'{lista_incidentes(v, abiertos)}</section>' if abiertos else "")

    cuerpo = f"""<p class="migas"><a href="/">Panel</a> · {e(app.grupo)}</p>
<div class="cabeza-app"><div><h1>{e(app.nombre)} {pastilla(estado)}</h1>{descripcion}</div>{acciones}</div>
{avisos(v)}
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
    if s is None or estado not in ("fallo", "aviso", "arrancando"):
        return ""
    x = explicar(c, s.resultado.detalle)
    titulo = {"fallo": "Qué significa", "aviso": "Qué significa este fallo",
              "arrancando": "Qué significa (si no se arregla solo al terminar de arrancar)"}[estado]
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
        linea += (f'<p class="suave">Funciona sin interrupción desde hace {duracion(ahora - s.desde)}'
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
