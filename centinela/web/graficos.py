"""Gráficas en SVG generadas en el servidor (sin JavaScript ni bibliotecas)."""

from __future__ import annotations

from datetime import date, datetime
from html import escape

from .formato import porcentaje


SIN_DATOS = "sin datos (nadie comprobaba: servidor apagado o Centinela parado)"


def clase_disponibilidad(r: float | None) -> str:
    if r is None:
        return "sin-datos"
    if r >= 0.999:
        return "bien"
    if r >= 0.99:
        return "leve"
    return "grave"


def barras(serie: list[tuple[str, float | None]], etiqueta: str,
           inicio_texto: str, fin_texto: str = "ahora") -> str:
    """Una barra por tramo (texto del tramo, disponibilidad), coloreada según esta."""
    ancho, hueco, alto = 6, 2, 30
    total = len(serie) * (ancho + hueco) - hueco
    rects = []
    for i, (tramo, r) in enumerate(serie):
        texto = f"{tramo}: " + (SIN_DATOS if r is None else porcentaje(r))
        rects.append(
            f'<rect class="{clase_disponibilidad(r)}" x="{i * (ancho + hueco)}" y="0" '
            f'width="{ancho}" height="{alto}" rx="1.5"><title>{escape(texto)}</title></rect>')
    return (f'<figure class="tramos"><svg class="barras" viewBox="0 0 {total} {alto}" '
            f'preserveAspectRatio="none" role="img" aria-label="{escape(etiqueta)}">'
            f'{"".join(rects)}</svg><figcaption><span>{escape(inicio_texto)}</span>'
            f'<span>{escape(fin_texto)}</span></figcaption></figure>')


def serie_dias(serie: list[tuple[date, float | None]]) -> list[tuple[str, float | None]]:
    return [(f"{dia:%d/%m/%Y}", r) for dia, r in serie]


def serie_horas(serie: list[tuple[int, float | None]], horas: int
                ) -> list[tuple[str, float | None]]:
    resultado = []
    for inicio, r in serie:
        a, b = datetime.fromtimestamp(inicio), datetime.fromtimestamp(inicio + horas * 3600)
        resultado.append((f"{a:%d/%m %H:%M}–{b:%H:%M}", r))
    return resultado


def grafica_latencia(serie: list[tuple[int, float | None]], formato_hora: str,
                     inicio_texto: str) -> str:
    """Línea de latencia media con área; los huecos sin datos cortan la línea."""
    valores = [v for _, v in serie if v is not None]
    if not valores:
        return '<p class="vacio-grafica">Sin datos de latencia en este periodo.</p>'
    ancho, alto, margen_sup, margen_inf = 600, 120, 8, 4
    tope = _tope(max(valores))
    n = len(serie)
    paso = ancho / max(1, n - 1)

    def y(v: float) -> float:
        return margen_sup + (alto - margen_sup - margen_inf) * (1 - v / tope)

    tramos: list[list[tuple[float, float]]] = [[]]
    for i, (_, v) in enumerate(serie):
        if v is None:
            if tramos[-1]:
                tramos.append([])
            continue
        tramos[-1].append((i * paso, y(v)))
    lineas, areas = [], []
    for t in tramos:
        if not t:
            continue
        if len(t) == 1:  # un punto aislado: se dibuja como un trazo corto
            x0, y0 = t[0]
            t = [(max(0, x0 - paso / 2), y0), (min(ancho, x0 + paso / 2), y0)]
        puntos = " ".join(f"{x:.1f},{yy:.1f}" for x, yy in t)
        lineas.append(f'<polyline class="linea" points="{puntos}"/>')
        areas.append(f'<polygon class="area" points="{t[0][0]:.1f},{alto} {puntos} '
                     f'{t[-1][0]:.1f},{alto}"/>')

    # Zonas invisibles para que el navegador muestre el valor al pasar por encima.
    zonas = []
    for i, (ts, v) in enumerate(serie):
        if v is None:
            continue
        texto = f"{datetime.fromtimestamp(ts):{formato_hora}} · {round(v)} ms"
        zonas.append(f'<rect class="zona" x="{max(0, i * paso - paso / 2):.1f}" y="0" '
                     f'width="{paso:.1f}" height="{alto}"><title>{escape(texto)}</title></rect>')

    guias = "".join(
        f'<line class="guia" x1="0" x2="{ancho}" y1="{y(tope * f):.1f}" y2="{y(tope * f):.1f}"/>'
        for f in (0.5, 1))
    inicio = datetime.fromtimestamp(serie[0][0])
    fin = datetime.fromtimestamp(serie[-1][0])
    return f"""<figure class="grafica">
<div class="eje-y"><span>{_num(tope)} ms</span><span>{_num(tope / 2)}</span><span>0</span></div>
<svg viewBox="0 0 {ancho} {alto}" preserveAspectRatio="none" role="img"
 aria-label="Latencia media entre {inicio:{formato_hora}} y {fin:{formato_hora}}">
{guias}{"".join(areas)}{"".join(lineas)}{"".join(zonas)}</svg>
<figcaption><span>{escape(inicio_texto)}</span><span>ahora</span></figcaption>
</figure>"""


def _num(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def _tope(maximo: float) -> float:
    """Redondea hacia arriba a 1, 2 o 5 × 10^n para que el eje se lea bien."""
    tope = 1.0
    while True:
        for f in (1, 2, 5):
            if maximo <= tope * f:
                return tope * f
        tope *= 10
