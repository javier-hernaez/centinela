"""Piezas comunes a todas las páginas: la plantilla, el estado de cada
comprobación en palabras y las barras de disponibilidad."""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass
from functools import cached_property
from html import escape as e

from ... import __version__, sistema
from ...config import App, Comprobacion
from ...explicaciones import explicar
from ...monitor import Monitor
from ...tipos import TIPOS
from .. import graficos
from ..formato import duracion, fecha_hora, hace, ms, porcentaje


PERIODOS = {"24h": ("24 horas", 86400, "%H:%M"),
            "7d": ("7 días", 7 * 86400, "%d/%m %H:%M"),
            "30d": ("30 días", 30 * 86400, "%d/%m")}
# (número de barras, horas por barra); 0 = una barra por día.
BARRAS = {"24h": (24, 1), "7d": (42, 4), "30d": (30, 0)}

ETIQUETAS = {"ok": "Funciona", "fallo": "Caída", "pendiente": "Comprobando…",
             "arrancando": "Arrancando…", "mantenimiento": "En mantenimiento", "aviso": "Ha fallado",
             "desactivada": "Desactivada", "vacia": "Sin comprobaciones"}
# Símbolo de cada estado: el color no debe ser lo único que lo distinga.
ICONOS = {"ok": "✓", "fallo": "✕", "aviso": "!", "arrancando": "…", "mantenimiento": "~", "pendiente": "…",
          "desactivada": "–", "vacia": "–"}
GRAVEDAD = {"fallo": 0, "arrancando": 1, "mantenimiento": 2}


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


def boton_post(v: Vista, accion: str, texto: str, clase: str = "secundario",
               campos: dict[str, str] | None = None) -> str:
    ocultos = "".join(f'<input type="hidden" name="{e(k)}" value="{e(valor)}">'
                      for k, valor in (campos or {}).items())
    return (f'<form method="post" action="{e(accion)}" class="en-linea">{campo_csrf(v)}{ocultos}'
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
    if estado == "mantenimiento":
        return f"No responde ({detalle}); está en mantenimiento y no cuenta como caída"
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


def lista_incidentes(v: Vista, incidentes, explicar_fallo: bool = True) -> str:
    etiquetas = {c.clave: (a, c) for a in v.config.apps for c in a.comprobaciones}
    filas = []
    for inc in incidentes:
        app, c = etiquetas.get(inc.clave, (None, None))
        nombre = (f'<a href="{url_app(app)}">{e(app.nombre)}</a> · {e(c.nombre)}'
                  if app else e(inc.clave))
        significa = (f'<p class="significa">{e(explicar(c, inc.detalle).significa)}</p>'
                     if c and explicar_fallo else "")
        filas.append(f"""<li><div class="incidente-cabeza"><span class="pastilla fallo">En curso</span>
<b>{nombre}</b></div>
<p><b>{e(inc.detalle)}</b></p>{significa}
<p class="suave">Desde {fecha_hora(inc.inicio)} · dura ya {duracion(inc.duracion)}</p></li>""")
    return f'<ul class="incidentes">{"".join(filas)}</ul>'

SIN_INCIDENTES = '<p class="suave">Ningún incidente en curso.</p>'


def pastilla_nivel(clase: str, texto: str) -> str:
    return f'<span class="pastilla {clase}">{e(texto)}</span>'


def medidor(fraccion: float | None, nivel: str, etiqueta: str) -> str:
    if fraccion is None:
        return ""
    ancho = max(0.0, min(1.0, fraccion)) * 100
    return (f'<svg class="medidor" viewBox="0 0 100 6" preserveAspectRatio="none" role="img" '
            f'aria-label="{e(etiqueta)}"><rect class="medidor-fondo" width="100" height="6" rx="3"/>'
            f'<rect class="medidor-{nivel}" width="{ancho:.1f}" height="6" rx="3"/></svg>')


def error(v: Vista, codigo: int, mensaje: str) -> str:
    return pagina(v, str(codigo), f'<section class="vacio"><h1>{e(mensaje)}</h1>'
                                  '<p><a href="/">Volver al panel</a></p></section>')
