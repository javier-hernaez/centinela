"""Servidor HTTP: `/estado` (JSON para el monitor externo) y `/` (vista rápida)."""

from __future__ import annotations

import html
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .monitor import Monitor

log = logging.getLogger("centinela")


def crear_servidor(monitor: Monitor, host: str, puerto: int) -> ThreadingHTTPServer:
    class Manejador(BaseHTTPRequestHandler):
        server_version = "centinela"
        sys_version = ""

        def do_GET(self):
            self._responder(con_cuerpo=True)

        def do_HEAD(self):
            self._responder(con_cuerpo=False)

        def _responder(self, con_cuerpo: bool):
            ruta = self.path.split("?", 1)[0]
            if ruta == "/estado":
                estado = monitor.instantanea()
                cuerpo = json.dumps(estado, ensure_ascii=False, indent=2).encode()
                tipo = "application/json; charset=utf-8"
            elif ruta == "/":
                estado = monitor.instantanea()
                cuerpo = pagina(estado).encode()
                tipo = "text/html; charset=utf-8"
            else:
                self._enviar(404, b"no encontrado\n", "text/plain; charset=utf-8", con_cuerpo)
                return
            codigo = 200 if estado["estado"] == "ok" else 503
            self._enviar(codigo, cuerpo, tipo, con_cuerpo)

        def _enviar(self, codigo, cuerpo, tipo, con_cuerpo):
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if con_cuerpo:
                self.wfile.write(cuerpo)

        def log_message(self, formato, *args):
            log.debug("%s %s", self.address_string(), formato % args)

    return ThreadingHTTPServer((host, puerto), Manejador)


ETIQUETAS = {"ok": "OK", "fallo": "FALLO", "pendiente": "…", "desactivada": "desactivada"}


def pagina(estado: dict) -> str:
    e = html.escape
    filas = []
    for app in estado["apps"]:
        filas.append(
            f'<tr class="app {app["estado"]}"><th colspan="3">{e(app["nombre"])}</th>'
            f'<td>{ETIQUETAS[app["estado"]]}</td></tr>'
        )
        for c in app["comprobaciones"]:
            filas.append(
                f'<tr class="{c["estado"]}"><td>{e(c["nombre"])}</td>'
                f'<td>{e(c.get("tipo", ""))}</td><td>{e(c.get("detalle", ""))}</td>'
                f'<td>{ETIQUETAS[c["estado"]]}</td></tr>'
            )
    avisos = "".join(f'<p class="aviso">{e(a)}</p>' for a in estado["avisos"])
    general = "Todo en marcha" if estado["estado"] == "ok" else "Hay fallos"
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>Centinela</title>
<style>
:root {{ --fondo:#fafafa; --texto:#1d1d1f; --suave:#6e6e73; --linea:#e2e2e6;
  --ok:#1a7f37; --fallo:#c0262d; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --fondo:#151517; --texto:#ececef; --suave:#9a9aa1; --linea:#2c2c31;
    --ok:#4ac26b; --fallo:#ff6b6b; }} }}
body {{ background:var(--fondo); color:var(--texto); margin:0 auto; max-width:56rem;
  padding:1.5rem 1rem; font:15px/1.45 system-ui, sans-serif; }}
h1 {{ font-size:1.4rem; margin:0 0 .25rem; }}
.resumen {{ color:var(--suave); margin:0 0 1.25rem; }}
.resumen b.ok {{ color:var(--ok); }} .resumen b.fallo {{ color:var(--fallo); }}
.aviso {{ border-left:3px solid var(--fallo); padding:.25rem .75rem; }}
.tabla {{ overflow-x:auto; }}
table {{ border-collapse:collapse; width:100%; }}
td, th {{ text-align:left; padding:.35rem .5rem; border-bottom:1px solid var(--linea);
  vertical-align:top; }}
tr.app th {{ padding-top:1rem; font-size:1.02rem; }}
td:nth-child(2), td:nth-child(3) {{ color:var(--suave); }}
td:last-child {{ white-space:nowrap; font-weight:600; }}
tr.ok td:last-child {{ color:var(--ok); }} tr.fallo td:last-child {{ color:var(--fallo); }}
tr.desactivada {{ opacity:.55; }}
</style></head><body>
<h1>Centinela</h1>
<p class="resumen"><b class="{estado["estado"]}">{general}</b> · última ronda
{e(estado["ultima_ronda"] or "todavía ninguna")}</p>
{avisos}
<div class="tabla"><table>{"".join(filas)}</table></div>
</body></html>
"""
