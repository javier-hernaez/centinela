import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from centinela.comprobaciones import Resultado
from centinela.monitor import Monitor
from centinela.servidor import crear_servidor, pagina

CONFIG = """
[general]
fallos_para_alerta = 2

[[app]]
nombre = "Web"
  [[app.comprobacion]]
  nombre = "salud"
  tipo = "http"
  url = "http://web/"

[[app]]
nombre = "Otra"
activa = {activa_otra}
  [[app.comprobacion]]
  tipo = "tcp"
  host = "otra"
  puerto = 1
"""


class Falso:
    """Sustituye a `ejecutar`: devuelve lo que diga `fallan`."""

    def __init__(self):
        self.fallan: set[str] = set()
        self.llamadas: list[str] = []

    def __call__(self, c, tiempo_maximo, socket_docker):
        self.llamadas.append(c.clave)
        if c.clave in self.fallan:
            return Resultado(False, "HTTP 500", 3)
        return Resultado(True, "HTTP 200", 3)


class TestMonitor(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ruta = Path(d.name) / "centinela.toml"
        self.escribir(activa_otra="true")
        self.falso = Falso()
        self.m = Monitor(self.ruta, ejecutar=self.falso)

    def escribir(self, **valores):
        texto = CONFIG.format(**valores) if valores else CONFIG
        self.ruta.write_text(texto)
        # El mtime del sistema de ficheros puede no cambiar si se escribe dos
        # veces en el mismo instante: se fuerza para que la recarga lo vea.
        t = time.time() + getattr(self, "_avance", 0)
        self._avance = getattr(self, "_avance", 0) + 10
        os.utime(self.ruta, (t, t))

    def test_antes_de_la_primera_ronda_no_da_ok(self):
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "fallo")
        self.assertTrue(e["avisos"])

    def test_todo_bien(self):
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "ok")
        self.assertEqual(e["fallan"], [])
        self.assertEqual([a["estado"] for a in e["apps"]], ["ok", "ok"])

    def test_un_fallo_aislado_no_alerta_y_dos_seguidos_si(self):
        self.falso.fallan = {"Web/salud"}
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "ok")
        self.assertEqual(e["apps"][0]["comprobaciones"][0]["fallos_seguidos"], 1)

        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "fallo")
        self.assertEqual(e["fallan"], ["Web/salud"])
        self.assertEqual(e["apps"][0]["estado"], "fallo")

        self.falso.fallan = set()
        self.m.ronda()
        self.assertEqual(self.m.instantanea()["estado"], "ok")

    def test_desactivar_una_app_en_caliente(self):
        self.falso.fallan = {"Otra/tcp"}
        self.m.ronda()
        self.m.ronda()
        self.assertEqual(self.m.instantanea()["fallan"], ["Otra/tcp"])

        self.escribir(activa_otra="false")
        self.m.recargar_si_cambia()
        self.falso.llamadas.clear()
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "ok")
        self.assertEqual(e["apps"][1]["estado"], "desactivada")
        self.assertNotIn("Otra/tcp", self.falso.llamadas)

    def test_config_rota_mantiene_la_anterior(self):
        self.ruta.write_text("esto no es toml [")
        os.utime(self.ruta, (time.time() + 100, time.time() + 100))
        self.m.recargar_si_cambia()
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "ok")
        self.assertEqual(len(e["apps"]), 2)
        self.assertIn("configuración no aplicada", e["avisos"][0])

    def test_rondas_caducadas_dan_fallo(self):
        self.m.ronda()
        self.m.ultima_ronda -= 3600
        self.assertEqual(self.m.instantanea()["estado"], "fallo")


class TestServidor(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        ruta = Path(d.name) / "centinela.toml"
        ruta.write_text(CONFIG.format(activa_otra="true"))
        self.falso = Falso()
        self.m = Monitor(ruta, ejecutar=self.falso)
        self.srv = crear_servidor(self.m, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def pedir(self, ruta, metodo="GET"):
        peticion = urllib.request.Request(self.base + ruta, method=metodo)
        try:
            with urllib.request.urlopen(peticion, timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def test_estado_ok_y_fallo(self):
        self.m.ronda()
        codigo, cuerpo, cabeceras = self.pedir("/estado")
        self.assertEqual(codigo, 200)
        self.assertEqual(json.loads(cuerpo)["estado"], "ok")
        self.assertEqual(cabeceras["Cache-Control"], "no-store")

        self.falso.fallan = {"Web/salud"}
        self.m.ronda()
        self.m.ronda()
        codigo, cuerpo, _ = self.pedir("/estado")
        self.assertEqual(codigo, 503)
        self.assertEqual(json.loads(cuerpo)["fallan"], ["Web/salud"])

    def test_head_pagina_y_404(self):
        self.m.ronda()
        codigo, cuerpo, _ = self.pedir("/estado", "HEAD")
        self.assertEqual((codigo, cuerpo), (200, b""))
        codigo, cuerpo, _ = self.pedir("/")
        self.assertEqual(codigo, 200)
        self.assertIn(b"Todo en marcha", cuerpo)
        self.assertEqual(self.pedir("/otra")[0], 404)

    def test_la_pagina_escapa_los_nombres(self):
        html = pagina({"estado": "ok", "ultima_ronda": None, "avisos": [],
                       "apps": [{"nombre": "<script>", "estado": "ok", "comprobaciones": []}]})
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
