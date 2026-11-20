import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

from centinela.comprobaciones import ejecutar, evaluar_contenedor
from centinela.config import Comprobacion


def comp(tipo, **opciones):
    return Comprobacion("App", tipo, tipo, opciones)


class ServidorDePrueba:
    """Servidor HTTP local cuyas respuestas fija cada prueba."""

    def __init__(self):
        self.codigo, self.cuerpo = 200, b"ok"
        prueba = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(prueba.codigo)
                self.end_headers()
                self.wfile.write(prueba.cuerpo)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


def puerto_cerrado() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestHttp(unittest.TestCase):
    def setUp(self):
        self.s = ServidorDePrueba()
        self.addCleanup(self.s.cerrar)

    def test_ok(self):
        r = ejecutar(comp("http", url=self.s.url), 2, "")
        self.assertTrue(r.ok)
        self.assertEqual(r.detalle, "HTTP 200")

    def test_error_http(self):
        self.s.codigo = 503
        r = ejecutar(comp("http", url=self.s.url), 2, "")
        self.assertFalse(r.ok)
        self.assertEqual(r.detalle, "HTTP 503")

    def test_estado_esperado_y_texto(self):
        self.s.codigo, self.s.cuerpo = 401, b'{"status": "up"}'
        self.assertTrue(ejecutar(comp("http", url=self.s.url, estado_esperado=401), 2, "").ok)
        self.assertTrue(ejecutar(comp("http", url=self.s.url, estado_esperado=[200, 401],
                                      contiene='"up"'), 2, "").ok)
        r = ejecutar(comp("http", url=self.s.url, estado_esperado=401, contiene="down"), 2, "")
        self.assertFalse(r.ok)
        self.assertIn("falta el texto", r.detalle)

    def test_conexion_rechazada_sin_revelar_la_direccion(self):
        r = ejecutar(comp("http", url=f"http://127.0.0.1:{puerto_cerrado()}/"), 2, "")
        self.assertFalse(r.ok)
        self.assertEqual(r.detalle, "conexión rechazada")


class TestTcp(unittest.TestCase):
    def test_abierto_y_cerrado(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            self.assertTrue(ejecutar(comp("tcp", host="127.0.0.1",
                                          puerto=s.getsockname()[1]), 2, "").ok)
        self.assertFalse(ejecutar(comp("tcp", host="127.0.0.1", puerto=puerto_cerrado()), 2, "").ok)


class TestEvaluarContenedor(unittest.TestCase):
    def test_casos(self):
        casos = [
            ({"Status": "running"}, True, "en marcha"),
            ({"Status": "running", "Health": {"Status": "healthy"}}, True, "en marcha (healthy)"),
            ({"Status": "running", "Health": {"Status": "unhealthy"}}, False, "en marcha pero unhealthy"),
            ({"Status": "running", "Health": {"Status": "starting"}}, False, "arrancando"),
            ({"Status": "exited", "ExitCode": 137}, False, "exited (código 137)"),
            ({"Status": "running", "Restarting": True}, False, "reiniciándose en bucle"),
        ]
        for estado, ok, detalle in casos:
            with self.subTest(estado):
                self.assertEqual(evaluar_contenedor({"State": estado}), (ok, detalle))


class DockerFalso:
    """Imita la API de Docker sobre un socket Unix."""

    def __init__(self, contenedores: dict[str, dict]):
        self.dir = tempfile.TemporaryDirectory()
        self.ruta = os.path.join(self.dir.name, "docker.sock")
        datos = contenedores

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/containers/json"):
                    cuerpo = [{"Id": i, "Labels": c["Labels"]} for i, c in datos.items()]
                elif self.path.split("/")[2] in datos:
                    cuerpo = {"State": datos[self.path.split("/")[2]]["State"]}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                b = json.dumps(cuerpo).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def address_string(self):
                return "unix"

            def log_message(self, *a):
                pass

        class ServidorUnix(ThreadingHTTPServer):
            address_family = socket.AF_UNIX

            def server_bind(self):
                self.socket.bind(self.server_address)

        self.srv = ServidorUnix(self.ruta, H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.dir.cleanup()


def contenedor(servicio, estado, oneoff="False"):
    return {"Labels": {"com.docker.compose.service": servicio,
                       "com.docker.compose.oneoff": oneoff},
            "State": estado}


class TestDocker(unittest.TestCase):
    def docker(self, contenedores):
        d = DockerFalso(contenedores)
        self.addCleanup(d.cerrar)
        return d.ruta

    def test_proyecto_sano(self):
        ruta = self.docker({
            "a1": contenedor("app", {"Status": "running", "Health": {"Status": "healthy"}}),
            "w1": contenedor("worker", {"Status": "running"}),
            "x1": contenedor("migrar", {"Status": "exited", "ExitCode": 0}, oneoff="True"),
        })
        r = ejecutar(comp("docker", proyecto="p"), 2, ruta)
        self.assertEqual((r.ok, r.detalle), (True, "2 contenedores en marcha"))

    def test_proyecto_con_un_servicio_caido(self):
        ruta = self.docker({
            "a1": contenedor("app", {"Status": "running"}),
            "w1": contenedor("worker", {"Status": "exited", "ExitCode": 1}),
        })
        r = ejecutar(comp("docker", proyecto="p"), 2, ruta)
        self.assertEqual((r.ok, r.detalle), (False, "worker: exited (código 1)"))
        self.assertTrue(ejecutar(comp("docker", proyecto="p", ignorar=["worker"]), 2, ruta).ok)

    def test_proyecto_sin_contenedores(self):
        r = ejecutar(comp("docker", proyecto="p"), 2, self.docker({}))
        self.assertEqual((r.ok, r.detalle), (False, "no hay contenedores del proyecto"))

    def test_contenedor_por_nombre(self):
        ruta = self.docker({"web": contenedor("web", {"Status": "running"})})
        self.assertTrue(ejecutar(comp("docker", contenedor="web"), 2, ruta).ok)
        r = ejecutar(comp("docker", contenedor="otro"), 2, ruta)
        self.assertEqual((r.ok, r.detalle), (False, "el contenedor no existe"))

    def test_sin_docker(self):
        r = ejecutar(comp("docker", proyecto="p"), 2, str(Path(tempfile.gettempdir()) / "no-existe.sock"))
        self.assertFalse(r.ok)


if __name__ == "__main__":
    unittest.main()
