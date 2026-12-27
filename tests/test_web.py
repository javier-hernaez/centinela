import http.client
import json
import re
import threading
import time
import tomllib
import unittest
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from centinela.almacen import Almacen
from centinela.autenticacion import Autenticacion, Saturado
from centinela.monitor import Monitor
from centinela.web.servidor import crear_servidor

from .test_monitor import WEB, Falso
from .utilidades import ConInstancia

CLAVE = "una-clave-bien-larga"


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
        texto = r.read().decode(errors="replace")  # los iconos PNG no son texto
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
    panel_publico = False
    general = ""

    def setUp(self):
        super().setUp()
        self.escribir_app("web", WEB)
        if self.panel_publico:
            self.rutas.general.write_text("[general]\npanel_publico = true\n")
        elif self.general:
            self.rutas.general.write_text(f"[general]\n{self.general}\n")
        self.almacen = Almacen(self.rutas.base_de_datos)
        self.falso = Falso()
        self.monitor = Monitor(self.rutas, self.almacen, ejecutar=self.falso)
        self.auth = Autenticacion(self.rutas.datos, self.almacen)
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


class TestPrivado(ConServidor):
    def test_sin_sesion_solo_se_ve_la_salud_y_la_entrada(self):
        for ruta in ("/", "/incidentes", "/servidor", "/app/web", "/app/nada", "/no-existe",
                     "/descubrir"):
            with self.subTest(ruta):
                codigo, _, r = self.c.get(ruta)
                self.assertEqual((codigo, r.getheader("Location")), (303, "/entrar"))
        for ruta in ("/estado", "/entrar", "/estilos.css", "/icono.svg", "/manifest.webmanifest",
                     "/icono-192.png", "/icono-512.png", "/icono-180.png"):
            with self.subTest(ruta):
                self.assertEqual(self.c.get(ruta)[0], 200)
        self.assertEqual(self.c.post("/", {})[0], 303)
        self.assertNotIn('href="/incidentes"', self.c.get("/entrar")[1])

    def test_estado_sin_sesion_no_cuenta_que_se_vigila(self):
        self.falso.fallan = {"http://web/"}
        self.monitor.ronda()
        self.monitor.ronda()
        codigo, texto, _ = self.c.get("/estado")
        self.assertEqual(codigo, 503)
        self.assertEqual(set(json.loads(texto)), {"estado", "ultima_ronda"})
        self.c.entrar()
        codigo, texto, _ = self.c.get("/estado")
        self.assertEqual((codigo, json.loads(texto)["fallan"]), (503, ["Web/salud"]))

    def test_con_sesion_se_ve_el_panel(self):
        self.c.entrar()
        for ruta in ("/", "/incidentes", "/app/web"):
            with self.subTest(ruta):
                self.assertEqual(self.c.get(ruta)[0], 200)


class TestPublico(ConServidor):
    panel_publico = True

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

    def test_barras_recientes_e_incidentes_en_curso(self):
        def barras(ruta):
            return len(re.findall(r'<rect class="(?:bien|leve|grave|sin-datos)"', self.c.get(ruta)[1]))

        self.assertIn("hace 24 horas", self.c.get("/")[1])
        self.assertEqual(barras("/"), 24)
        self.assertEqual(barras("/app/web"), 24)
        self.assertIn("Últimos 7 días", self.c.get("/app/web?periodo=7d")[1])
        self.assertEqual(barras("/app/web?periodo=7d"), 42)
        self.assertEqual(barras("/app/web?periodo=30d"), 30)

        self.falso.fallan = {"http://web/"}
        self.monitor.ronda()
        self.monitor.ronda()
        self.assertIn("Incidentes en curso", self.c.get("/")[1])
        self.falso.fallan = set()
        self.monitor.ronda()
        for ruta in ("/", "/app/web", "/incidentes"):
            with self.subTest(ruta):
                texto = self.c.get(ruta)[1]
                self.assertNotIn("Resuelto", texto)
                self.assertNotIn("pastilla fallo\">En curso", texto)

    def test_panel_explica_lo_que_pasa(self):
        texto = self.c.get("/")[1]
        for trozo in ("Cómo leer este panel", "Servidor y vigilancia", "Encendido desde",
                      "Última ronda", "HTTP 200"):
            self.assertIn(trozo, texto)
        self.assertEqual(self.c.get("/servidor")[0], 200)

        self.falso.fallan = {"http://web/"}
        self.monitor.ronda()
        self.assertIn("Ha fallado 1 vez", self.c.get("/")[1])
        self.monitor.ronda()
        texto = self.c.get("/app/web")[1]
        self.assertIn("Qué significa", texto)
        self.assertIn("La app está en marcha, pero ha fallado", texto)   # HTTP 500
        # Los consejos y las órdenes para investigar son solo para quien administra.
        self.assertNotIn("Qué puedes hacer", texto)
        self.assertNotIn("Para investigar en el servidor", texto)
        self.c.entrar()
        texto = self.c.get("/app/web")[1]
        self.assertIn("Qué puedes hacer", texto)
        self.assertIn("curl -sS", texto)

    def test_movil_pestanas_y_lo_caido_primero(self):
        _, texto, r = self.c.get("/")
        self.assertIn('<a href="/" aria-current="page">Panel</a>', texto)
        self.assertIn('rel="manifest"', texto)
        self.assertIn("manifest-src 'self'", r.getheader("Content-Security-Policy"))
        manifiesto = json.loads(self.c.get("/manifest.webmanifest")[1])
        self.assertEqual(manifiesto["display"], "standalone")

        self.escribir_app("zzz", WEB.replace('"Web"', '"Zeta"').replace("http://web/", "http://zzz/"))
        self.monitor.recargar()
        self.falso.fallan = {"http://zzz/"}
        self.monitor.ronda()
        self.monitor.ronda()
        texto = self.c.get("/")[1]
        self.assertLess(texto.index('href="/app/zzz"'), texto.index('href="/app/web"'))
        self.assertIn('class="insignia"', texto)
        self.assertTrue(texto.split("<title>")[1].startswith("✕ 1 comprobación caída"))
        self.assertIn("Con fallos:", self.c.get("/app/zzz")[1])

    def test_los_nombres_se_escapan(self):
        self.escribir_app("raro", 'nombre = "<script>alert(1)</script>"')
        self.monitor.recargar()
        texto = self.c.get("/")[1]
        self.assertNotIn("<script>alert", texto)
        self.assertIn("&lt;script&gt;", texto)


class TestSesion(ConServidor):
    def test_clave_incorrecta_y_limite_de_intentos(self):
        with self.assertLogs("centinela", "WARNING") as registro:
            for _ in range(5):
                self.assertEqual(self.c.entrar("mala")[0], 401)
            self.assertEqual(self.c.entrar(CLAVE)[0], 429)
        self.assertIn("clave incorrecta desde 127.0.0.1", registro.output[0])

    def test_nadie_deja_fuera_a_los_demas(self):
        atacante = {"CF-Connecting-IP": "2001:db8:1:2::1"}
        with self.assertLogs("centinela", "WARNING"):
            for i in range(5):  # cambia de dirección, pero es la misma red
                otra = {"CF-Connecting-IP": f"2001:db8:1:2:{i}::9"}
                self.assertEqual(self.c.post("/entrar", {"clave": "mala"}, cabeceras=otra)[0], 401)
            self.assertEqual(self.c.post("/entrar", {"clave": CLAVE}, cabeceras=atacante)[0], 429)
        self.assertEqual(self.c.post("/entrar", {"clave": CLAVE}, cabeceras={"CF-Connecting-IP": "2001:db8:1:3::1"})[0], 303)
        self.assertEqual(self.c.entrar()[0], 303)

    def test_muchos_intentos_a_la_vez_no_se_cuelan(self):
        with ThreadPoolExecutor(20) as hilos, self.assertLogs("centinela", "WARNING"):
            codigos = list(hilos.map(lambda _: Cliente(self.srv.server_port).entrar("mala")[0], range(40)))
        self.assertEqual((codigos.count(401), codigos.count(429)), (5, 35))

    def test_salir_cierra_la_sesion_de_verdad(self):
        self.c.entrar()
        robada = Cliente(self.srv.server_port)
        robada.cookie = self.c.cookie
        self.assertEqual(robada.get("/nueva-pagina")[0], 200)
        self.c.post("/salir", {"csrf": self.c.csrf()})
        self.assertEqual(robada.get("/nueva-pagina")[0], 303)

    def test_si_hay_demasiadas_entradas_a_la_vez_lo_dice(self):
        with mock.patch.object(self.auth, "comprobar_clave", side_effect=Saturado):
            codigo, texto, _ = self.c.entrar()
        self.assertEqual(codigo, 503)
        self.assertIn("demasiadas entradas a la vez", texto)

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
        https = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.7"}
        _, _, r = self.c.post("/entrar", {"clave": CLAVE}, cabeceras=https)
        self.assertIn("Secure", r.getheader("Set-Cookie"))
        self.assertTrue(r.getheader("Set-Cookie").startswith("__Host-centinela="))
        self.assertIn("max-age=", r.getheader("Strict-Transport-Security"))
        self.assertEqual(self.c.pedir("GET", "/nueva-pagina", cabeceras=https)[0], 200)
        # Una cookie sin el prefijo la puede haber puesto otra web del mismo dominio.
        self.c.cookie = self.c.cookie.removeprefix("__Host-")
        self.assertEqual(self.c.pedir("GET", "/nueva-pagina", cabeceras=https)[0], 303)

    def test_csrf_y_origen(self):
        self.c.entrar()
        datos = {"nombre": "X", "url": "https://x.example/"}
        self.assertEqual(self.c.post("/nueva-pagina", {**datos, "csrf": "falso"})[0], 403)
        token = self.c.csrf()
        codigo, _, _ = self.c.post("/nueva-pagina", {**datos, "csrf": token},
                                   cabeceras={"Origin": "https://malo.example"})
        self.assertEqual(codigo, 403)
        codigo, _, _ = self.c.post("/nueva-pagina", {**datos, "csrf": token},
                                   cabeceras={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(codigo, 403)
        self.assertEqual(self.c.post("/nueva-pagina", {**datos, "csrf": token})[0], 303)

    def test_cabeceras_en_todas_las_respuestas(self):
        for ruta in ("/entrar", "/estado", "/estilos.css", "/no-existe"):
            with self.subTest(ruta):
                r = self.c.get(ruta)[2]
                self.assertEqual((r.getheader("X-Frame-Options"), r.getheader("X-Content-Type-Options"),
                                  r.getheader("Cross-Origin-Opener-Policy")), ("DENY", "nosniff", "same-origin"))
                self.assertIsNone(r.getheader("Strict-Transport-Security"))

    def test_otra_web_no_puede_hacerse_pasar_por_este_equipo(self):
        for nombre, codigo in (("localhost:8020", 200), ("[::1]:8020", 200), ("192.168.1.9", 200),
                               ("malo.example", 421), ("", 421), ("[", 421)):
            with self.subTest(nombre):
                self.assertEqual(self.c.pedir("GET", "/entrar", cabeceras={"Host": nombre})[0], codigo)


class TestDesdeFuera(ConServidor):
    general = ('dominios = ["Centinela.ejemplo.com"]\nclave_desde_fuera = false\ntimon = "https://timon.ejemplo.com/"\n')
    FUERA = {"Host": "centinela.ejemplo.com", "CF-Connecting-IP": "203.0.113.7", "X-Forwarded-Proto": "https"}

    def test_la_clave_solo_vale_en_el_servidor(self):
        with mock.patch.object(self.auth, "comprobar_clave") as comprobar:
            codigo, texto, r = self.c.post("/entrar", {"clave": CLAVE}, cabeceras=self.FUERA)
            comprobar.assert_not_called()
        self.assertEqual((codigo, r.getheader("Set-Cookie")), (403, None))
        self.assertIn('href="https://timon.ejemplo.com/abrir/centinela"', texto)
        self.assertNotIn('name="clave"', texto)
        self.assertNotIn('name="clave"', self.c.pedir("GET", "/entrar", cabeceras=self.FUERA)[1])
        self.assertIn('name="clave"', self.c.get("/entrar")[1])
        self.assertEqual(self.c.entrar()[0], 303)

    def test_solo_responde_a_sus_nombres(self):
        self.assertEqual(self.c.pedir("GET", "/estado", cabeceras={**self.FUERA, "Host": "otro.ejemplo.com"})[0], 421)
        self.assertEqual(self.c.pedir("GET", "/estado", cabeceras=self.FUERA)[0], 200)


class TestSinClave(ConServidor):
    con_clave = False
    panel_publico = True

    def test_solo_lectura(self):
        texto = self.c.get("/")[1]
        self.assertIn("python3 -m centinela clave", texto)
        with self.assertLogs("centinela", "WARNING"):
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

    def test_un_fichero_solo_de_las_carpetas_permitidas(self):
        carpeta = self.rutas.config.parent
        (carpeta / "copias").mkdir()
        (carpeta / "secreto").write_text("no me leas")
        (carpeta / "copias" / "atajo").symlink_to(carpeta / "secreto")
        nueva = {"nombre": "copia", "o_ruta": str(carpeta / "copias" / "estado.json")}
        codigo, texto, _ = self.post("/app/web/nueva?tipo=fichero", nueva)
        self.assertEqual(codigo, 422)
        self.assertIn("ahora: ninguna", texto)
        self.rutas.general.write_text(f'[general]\ncarpetas_ficheros = ["{carpeta}/copias"]\n')
        self.monitor.recargar(forzar=True)
        for mala in (carpeta / "secreto", carpeta / "copias" / ".." / "secreto", carpeta / "copias" / "atajo", "/etc/passwd", "~/.ssh/id"):
            with self.subTest(mala):
                self.assertEqual(self.post("/app/web/nueva?tipo=fichero", {**nueva, "o_ruta": str(mala)})[0], 422)
        self.assertEqual(self.post("/app/web/nueva?tipo=fichero", nueva)[0], 303)
        # Lo que se ha escrito a mano en el fichero de la app manda: se puede cambiar lo demás, pero no llevarlo a otro sitio.
        self.escribir_app("web", WEB + f'\n[[comprobacion]]\nnombre = "a-mano"\ntipo = "fichero"\nruta = "{carpeta}/secreto"\n')
        self.monitor.recargar(forzar=True)
        editada = {"nombre": "a-mano", "activa": "1", "o_ruta": f"{carpeta}/secreto", "o_horas_maximas": "5"}
        self.assertEqual(self.post("/app/web/c/a-mano/editar", editada)[0], 303)
        self.assertEqual(self.post("/app/web/c/a-mano/editar", {**editada, "o_ruta": f"{carpeta}/otro"})[0], 422)

    def test_mantenimiento_a_mano(self):
        self.falso.fallan = {"http://web/"}
        self.post("/app/web/mantenimiento", {"minutos": "30"})
        self.monitor.ronda()
        texto = self.c.get("/app/web")[1]
        self.assertIn("En mantenimiento hasta", texto)
        self.assertIn("Terminar ya", texto)
        self.assertEqual(self.c.get("/estado")[0], 200)
        self.post("/app/web/mantenimiento", {"minutos": "0"})
        self.assertIn("Poner en mantenimiento", self.c.get("/app/web")[1])
        self.assertEqual(self.post("/app/web/mantenimiento", {"minutos": "7"})[0], 400)

    def test_mantenimiento_previsto_desde_el_formulario(self):
        datos = {"nombre": "Web", "grupo": "Webs", "activa": "on"}
        self.post("/app/web/editar", {**datos, "mantenimiento": "04:00-04:30, dom 06:00-08:00"})
        self.assertEqual(self.app_en_disco("web")["mantenimiento"], ["04:00-04:30", "dom 06:00-08:00"])
        self.assertIn("04:00-04:30, dom 06:00-08:00", self.c.get("/app/web/editar")[1])
        codigo, texto, _ = self.post("/app/web/editar", {**datos, "mantenimiento": "cuando sea"})
        self.assertEqual(codigo, 422)
        self.assertIn("no es una ventana válida", texto)
        self.post("/app/web/editar", {**datos, "mantenimiento": ""})
        self.assertNotIn("mantenimiento", self.app_en_disco("web"))

    def test_latido_de_una_tarea(self):
        formulario = self.c.get("/app/web/nueva?tipo=latido")[1]
        clave = re.search(r'name="o_clave" value="([\w-]{32})"', formulario).group(1)
        self.post("/app/web/nueva?tipo=latido",
                  {"nombre": "tarea", "o_clave": clave, "o_cada_minutos": "60", "o_margen_minutos": "10"})
        self.assertIn(f"/latido/{clave}", self.c.get("/app/web")[1])

        tarea = Cliente(self.c.puerto)  # sin sesión, como un cron
        self.assertEqual(tarea.get(f"/latido/{clave}")[:2], (200, "ok\n"))
        self.assertEqual(tarea.post(f"/latido/{clave}/fallo", {"mensaje": "disco\nlleno"})[0], 200)
        [(ok, mensaje)] = self.almacen._consulta("SELECT ok, mensaje FROM latidos")
        self.assertEqual((ok, mensaje), (0, "disco lleno"))
        self.assertEqual(tarea.get("/latido/una-clave-que-no-existe")[0], 404)
        self.assertEqual(tarea.get("/latido/")[0], 404)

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
        self.c.entrar()
        inicio = time.monotonic()
        self.assertEqual(self.c.get("/")[0], 200)
        self.assertEqual(self.c.get("/app/web?periodo=7d")[0], 200)
        self.assertLess(time.monotonic() - inicio, 2)


if __name__ == "__main__":
    unittest.main()
