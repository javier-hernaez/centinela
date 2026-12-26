import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from centinela.almacen import Almacen
from centinela.avisos import Avisador, Cambio, Destino, enviar, redactar
from centinela.config import ErrorConfig, interpretar_general
from centinela.monitor import Monitor

from .test_monitor import WEB, Falso
from .utilidades import ConInstancia

CAIDA = Cambio("Web/salud", True, "HTTP 500", 1_700_000_000)
VUELTA = Cambio("Otra/tcp", False, "puerto abierto", 1_700_000_000)


class Buzon:
    """Servidor que guarda lo que recibe."""

    def __init__(self):
        self.recibido = []
        buzon = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
                buzon.recibido.append((dict(self.headers), cuerpo.decode()))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/tema"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


class TestEnvio(unittest.TestCase):
    def setUp(self):
        self.buzon = Buzon()
        self.addCleanup(self.buzon.cerrar)

    def test_texto(self):
        enviar(Destino(self.buzon.url, "texto", "Bearer x"), [VUELTA, CAIDA])
        [(cabeceras, cuerpo)] = self.buzon.recibido
        self.assertEqual(cuerpo, "Caída: Web/salud (HTTP 500)\nRecuperada: Otra/tcp")
        self.assertEqual((cabeceras["Title"], cabeceras["Authorization"]), ("Centinela", "Bearer x"))

    def test_json(self):
        enviar(Destino(self.buzon.url), [CAIDA])
        [(cabeceras, cuerpo)] = self.buzon.recibido
        datos = json.loads(cuerpo)
        self.assertEqual((datos["estado"], datos["texto"]), ("fallo", redactar([CAIDA])))
        self.assertEqual(datos["cambios"][0]["comprobacion"], "Web/salud")
        self.assertNotIn("Authorization", cabeceras)


class TestAvisador(unittest.TestCase):
    def test_reintenta_y_dice_por_que_no_sale(self):
        intentos = []

        def falla(destino, cambios):
            intentos.append(cambios)
            raise ConnectionRefusedError

        a = Avisador(falla, esperas=(0, 0))
        a.avisar(Destino("http://secreto.example/clave"), [CAIDA])
        a.esperar()
        self.assertEqual(len(intentos), 3)
        self.assertIn("ConnectionRefusedError", a.error)
        self.assertNotIn("secreto", a.error)
        a.avisar(None, [])   # se quita la dirección: ya no hay nada que avisar
        self.assertIsNone(a.error)

    def test_sin_destino_o_sin_cambios_no_manda_nada(self):
        a = Avisador(lambda *_: self.fail("no debería enviar"))
        a.avisar(None, [CAIDA])
        a.avisar(Destino("http://x/"), [])
        a.esperar()


class TestDesdeElMonitor(ConInstancia):
    def test_un_aviso_por_ronda_con_todo_lo_que_cambia(self):
        self.escribir_app("web", WEB)
        self.escribir_app("dos", WEB.replace('"Web"', '"Dos"').replace("http://web/", "http://dos/"))
        self.rutas.general.write_text('[avisos]\nurl = "http://buzon/"\n')
        almacen = Almacen(self.rutas.base_de_datos)
        self.addCleanup(almacen.cerrar)
        falso, enviados = Falso(), []
        avisador = Avisador(lambda destino, cambios: enviados.append((destino.url, cambios)))
        m = Monitor(self.rutas, almacen, ejecutar=falso, avisador=avisador)

        falso.fallan = {"http://web/", "http://dos/"}
        m.ronda()                       # primer fallo: aún no es una caída
        avisador.esperar()
        self.assertEqual(enviados, [])
        m.ronda()
        m.ronda()                       # sigue caído: no se repite
        avisador.esperar()
        [(url, cambios)] = enviados
        self.assertEqual(url, "http://buzon/")
        self.assertEqual({(c.etiqueta, c.caida) for c in cambios}, {("Web/salud", True), ("Dos/salud", True)})

        falso.fallan = {"http://dos/"}
        m.ronda()
        avisador.esperar()
        self.assertEqual([(c.etiqueta, c.caida) for c in enviados[-1][1]], [("Web/salud", False)])


class TestConfiguracion(unittest.TestCase):
    def test_apagado_por_defecto(self):
        self.assertIsNone(interpretar_general({}).avisos)
        self.assertIsNone(interpretar_general({"avisos": {"formato": "texto"}}).avisos)

    def test_errores(self):
        for malo in ({"url": "ftp://x"}, {"url": "https://x", "formato": "xml"}, {"direccion": "https://x"},
                     {"url": "https://x", "autorizacion": "a\nb"}):
            with self.subTest(malo), self.assertRaises(ErrorConfig):
                interpretar_general({"avisos": malo})


if __name__ == "__main__":
    unittest.main()
