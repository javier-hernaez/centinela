"""El servidor donde corre Centinela: sus medidas, sus paradas y los widgets del panel."""

from __future__ import annotations

import time
from html import escape as e

from ... import sistema
from ...almacen import Parada
from ..formato import duracion, fecha_hora, hace, ms, porcentaje
from .base import Vista, dato, medidor, pagina, pastilla_nivel


DIAS_PARADAS = 7
MAX_PARADAS = 20
CAUSAS = {
    "apagado": "El servidor estuvo apagado o reiniciándose (por ejemplo, por un corte de luz).",
    "centinela": "El servidor siguió encendido, pero Centinela estaba parado.",
    "desconocida": ("Nadie estaba comprobando: el servidor estuvo apagado o Centinela parado "
                    "(de antes de que Centinela empezara a apuntar sus arranques)."),
}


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
