import http.client
import json
import re
import threading
import time
import tomllib
import unittest
import urllib.parse

from centinela.almacen import Almacen
from centinela.autenticacion import Autenticacion
from centinela.monitor import Monitor
from centinela.web.servidor import crear_servidor

from .test_monitor import WEB, Falso
from .utilidades import ConInstancia

CLAVE = "una-clave-larga"


class Cliente:
    """Cliente HTTP mínimo que conserva la cookie de sesión."""

    def __init__(self, puerto: int):
        self.puerto = puerto
        self.cookie = ""

    def pedir(self, metodo, ruta, datos=None, cabeceras=None):
        conexion = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=10)
        cuerpo = urllib.parse.urlencode(datos).encode() if datos is not None else None
        cab = {"Content-Type": "application/x-www-form-urlencoded", **(cabeceras or {})}
        if self.cookie:
            cab["Cookie"] = self.cookie
        conexion.request(metodo, ruta, body=cuerpo, headers=cab)
        r = conexion.getresponse()
        texto = r.read().decode()
        galleta = r.getheader("Set-Cookie")
        if galleta:
            self.cookie = galleta.split(";")[0]
        conexion.close()
        return r.status, texto, r

    def get(self, ruta):
        return self.pedir("GET", ruta)

    def post(self, ruta, datos, **kw):
        return self.pedir("POST", ruta, datos, **kw)

    def entrar(self, clave=CLAVE):
        return self.post("/entrar", {"clave": clave})

    def csrf(self):
        _, texto, _ = self.get("/")
        return re.search(r'name="csrf" value="([0-9a-f]+)"', texto).group(1)


class ConServidor(ConInstancia):
    con_clave = True

    def setUp(self):
        super().setUp()
        self.escribir_app("web", WEB)
        self.almacen = Almacen(self.rutas.base_de_datos)
        self.falso = Falso()
        self.monitor = Monitor(self.rutas, self.almacen, ejecutar=self.falso)
        self.auth = Autenticacion(self.rutas.datos)
        if self.con_clave:
            self.auth.fijar_clave(CLAVE)
        self.monitor.ronda()
        self.srv = crear_servidor(self.monitor, self.auth, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.almacen.cerrar)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.c = Cliente(self.srv.server_port)

    def app_en_disco(self, app_id):
        return tomllib.loads((self.rutas.apps / f"{app_id}.toml").read_text())


class TestPublico(ConServidor):
    def test_estado_ok_y_fallo(self):
        codigo, texto, r = self.c.get("/estado")
        self.assertEqual(codigo, 200)
        self.assertEqual(json.loads(texto)["estado"], "ok")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")

        self.falso.fallan = {"http://web/"}
        self.monitor.ronda()
        self.monitor.ronda()
        codigo, texto, _ = self.c.get("/estado")
        self.assertEqual(codigo, 503)
        self.assertEqual(json.loads(texto)["fallan"], ["Web/salud"])

    def test_paginas_publicas(self):
        for ruta in ("/", "/incidentes", "/app/web", "/app/web?periodo=30d", "/entrar",
                     "/estilos.css", "/icono.svg"):
            with self.subTest(ruta):
                self.assertEqual(self.c.get(ruta)[0], 200)
        self.assertEqual(self.c.get("/app/nada")[0], 404)
        self.assertEqual(self.c.get("/no-existe")[0], 404)
        self.assertEqual(self.c.post("/", {})[0], 405)
        self.assertEqual(self.c.pedir("HEAD", "/estado")[0], 200)

    def test_sin_sesion_no_se_ven_los_objetivos(self):
        _, texto, r = self.c.get("/app/web")
        self.assertNotIn("http://web/", texto)
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        self.c.entrar()
        self.assertIn("http://web/", self.c.get("/app/web")[1])

    def test_las_rutas_de_administracion_piden_sesion(self):
        codigo, _, r = self.c.get("/nueva-pagina")
        self.assertEqual((codigo, r.getheader("Location")), (303, "/entrar"))
        self.assertEqual(self.c.post("/nueva-pagina", {"nombre": "x", "url": "http://x/"})[0], 403)
        self.assertFalse((self.rutas.apps / "x.toml").exists())

    def test_los_nombres_se_escapan(self):
        self.escribir_app("raro", 'nombre = "<script>alert(1)</script>"')
        self.monitor.recargar()
        texto = self.c.get("/")[1]
        self.assertNotIn("<script>alert", texto)
        self.assertIn("&lt;script&gt;", texto)


class TestSesion(ConServidor):
    def test_clave_incorrecta_y_limite_de_intentos(self):
        self.assertEqual(self.c.entrar("mala")[0], 401)
        for _ in range(9):
            self.c.entrar("mala")
        self.assertEqual(self.c.entrar(CLAVE)[0], 429)

    def test_entrar_y_salir(self):
        codigo, _, r = self.c.entrar()
        self.assertEqual(codigo, 303)
        galleta = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", galleta)
        self.assertIn("SameSite=Strict", galleta)
        self.assertNotIn("Secure", galleta)
        self.assertEqual(self.c.get("/nueva-pagina")[0], 200)
        self.c.post("/salir", {"csrf": self.c.csrf()})
        self.assertEqual(self.c.get("/nueva-pagina")[0], 303)

    def test_cookie_segura_tras_un_proxy_https(self):
        _, _, r = self.c.post("/entrar", {"clave": CLAVE}, cabeceras={"X-Forwarded-Proto": "https"})
        self.assertIn("Secure", r.getheader("Set-Cookie"))

    def test_csrf_y_origen(self):
        self.c.entrar()
        datos = {"nombre": "X", "url": "https://x.example/"}
        self.assertEqual(self.c.post("/nueva-pagina", {**datos, "csrf": "falso"})[0], 403)
        token = self.c.csrf()
        codigo, _, _ = self.c.post("/nueva-pagina", {**datos, "csrf": token},
                                   cabeceras={"Origin": "https://malo.example"})
        self.assertEqual(codigo, 403)
        self.assertEqual(self.c.post("/nueva-pagina", {**datos, "csrf": token})[0], 303)

    def test_panel_privado(self):
        self.rutas.general.write_text("[general]\npanel_publico = false\n")
        self.monitor.recargar(forzar=True)
        self.assertEqual(self.c.get("/")[0], 303)
        self.assertEqual(self.c.get("/estado")[0], 200)
        self.c.entrar()
        self.assertEqual(self.c.get("/")[0], 200)


class TestSinClave(ConServidor):
    con_clave = False

    def test_solo_lectura(self):
        texto = self.c.get("/")[1]
        self.assertIn("python3 -m centinela clave", texto)
        self.assertEqual(self.c.entrar("lo-que-sea-largo")[0], 401)


class TestAdministrar(ConServidor):
    def setUp(self):
        super().setUp()
        self.c.entrar()
        self.token = self.c.csrf()

    def post(self, ruta, datos=None):
        return self.c.post(ruta, {"csrf": self.token, **(datos or {})})

    def test_anadir_pagina(self):
        codigo, _, r = self.post("/nueva-pagina", {"nombre": "Mi web", "url": "https://x.example/",
                                                   "grupo": "", "contiene": "Hola"})
        self.assertEqual((codigo, r.getheader("Location")), (303, "/app/mi-web"))
        self.assertEqual(self.app_en_disco("mi-web"), {
            "nombre": "Mi web", "grupo": "Webs", "comprobacion": [
                {"nombre": "web", "tipo": "http", "url": "https://x.example/", "contiene": "Hola"}]})
        self.assertIsNotNone(self.monitor.config.app("mi-web"))

    def test_pagina_con_url_mala_no_se_crea(self):
        codigo, texto, _ = self.post("/nueva-pagina", {"nombre": "Mala", "url": "ftp://x"})
        self.assertEqual(codigo, 422)
        self.assertIn("http:// o https://", texto)
        self.assertFalse((self.rutas.apps / "mala.toml").exists())

    def test_app_completa(self):
        codigo, _, r = self.post("/nueva-app", {"nombre": "Tienda", "grupo": "", "descripcion": "Ventas"})
        self.assertEqual(r.getheader("Location"), "/app/tienda/nueva")
        self.assertIn("Contenedores de Docker", self.c.get("/app/tienda/nueva")[1])
        self.assertEqual(self.c.get("/app/tienda/nueva?tipo=tcp")[0], 200)

        self.post("/app/tienda/nueva?tipo=tcp", {"nombre": "", "o_host": "127.0.0.1", "o_puerto": "5432"})
        self.post("/app/tienda/nueva?tipo=http", {"nombre": "", "o_url": "https://t.example/",
                                                 "o_verificar_tls": "on"})
        codigo, texto, _ = self.post("/app/tienda/nueva?tipo=tcp", {"nombre": "tcp", "o_host": "x",
                                                                   "o_puerto": "1"})
        self.assertEqual(codigo, 422)
        self.assertIn("ya hay una comprobación", texto)
        self.assertEqual(self.app_en_disco("tienda")["comprobacion"], [
            {"nombre": "tcp", "tipo": "tcp", "host": "127.0.0.1", "puerto": 5432},
            {"nombre": "http", "tipo": "http", "url": "https://t.example/"},
        ])

    def test_editar_alternar_y_borrar(self):
        self.post("/app/web/editar", {"nombre": "Web pública", "grupo": "Webs", "descripcion": ""})
        datos = self.app_en_disco("web")
        self.assertEqual((datos["nombre"], datos["grupo"], datos.get("activa")),
                         ("Web pública", "Webs", False))

        self.post("/app/web/alternar")
        self.assertNotIn("activa", self.app_en_disco("web"))

        self.post("/app/web/c/salud/alternar")
        self.assertEqual(self.app_en_disco("web")["comprobacion"][0]["activa"], False)
        self.post("/app/web/c/salud/editar", {"nombre": "inicio", "o_url": "http://otra/",
                                              "o_verificar_tls": "on", "activa": "on"})
        self.assertEqual(self.app_en_disco("web")["comprobacion"],
                         [{"nombre": "inicio", "tipo": "http", "url": "http://otra/"}])

        self.assertEqual(self.c.get("/app/web/c/inicio/borrar")[0], 200)
        self.post("/app/web/c/inicio/borrar")
        self.assertEqual(self.app_en_disco("web").get("comprobacion", []), [])

        self.post("/app/web/borrar")
        self.assertFalse((self.rutas.apps / "web.toml").exists())
        self.assertIsNone(self.monitor.config.app("web"))

    def test_descubrir_sin_docker(self):
        self.rutas.general.write_text('[general]\ndocker = "/no/existe.sock"\n')
        self.monitor.recargar(forzar=True)
        self.assertIn("No se puede hablar con Docker", self.c.get("/descubrir")[1])

    def test_formularios_se_ven(self):
        for ruta in ("/nueva-pagina", "/nueva-app", "/app/web/editar",
                     "/app/web/c/salud/editar", "/app/web/borrar"):
            with self.subTest(ruta):
                self.assertEqual(self.c.get(ruta)[0], 200)


class TestRendimiento(ConServidor):
    def test_el_panel_responde_rapido_con_historial(self):
        ahora = int(time.time())
        for i in range(0, 7 * 86400, 300):
            self.almacen.registrar(ahora - i, [("web/salud", True, 50, ""), ("web", True, None, ""),
                                               ("*", True, None, "")])
        inicio = time.monotonic()
        self.assertEqual(self.c.get("/")[0], 200)
        self.assertEqual(self.c.get("/app/web?periodo=7d")[0], 200)
        self.assertLess(time.monotonic() - inicio, 2)


if __name__ == "__main__":
    unittest.main()
