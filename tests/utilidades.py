"""Piezas compartidas por las pruebas."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

from centinela import autenticacion
from centinela.config import Rutas, escribir_atomico

autenticacion.N = 2**8  # las pruebas no necesitan un hash caro


class ConInstancia(unittest.TestCase):
    """Prueba con carpetas de configuración y datos temporales."""

    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.rutas = Rutas(Path(carpeta.name) / "config", Path(carpeta.name) / "datos")
        self.rutas.preparar()

    def escribir_app(self, app_id: str, texto: str) -> None:
        ruta = self.rutas.apps / f"{app_id}.toml"
        existia = ruta.exists()
        escribir_atomico(ruta, texto)
        if existia:
            # Dos escrituras en el mismo instante pueden dejar igual el mtime.
            st = ruta.stat()
            os.utime(ruta, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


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


class DockerFalso:
    """Imita la API de Docker sobre un socket Unix."""

    def __init__(self, contenedores: dict[str, dict]):
        self.dir = tempfile.TemporaryDirectory()
        self.ruta = os.path.join(self.dir.name, "docker.sock")
        datos = contenedores

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/containers/json"):
                    cuerpo = [{"Id": i, "Names": [f"/{i}"], "Labels": c["Labels"]}
                              for i, c in datos.items()
                              if "all=true" in self.path or c["State"]["Status"] == "running"]
                elif self.path.split("/")[2] in datos:
                    c = datos[self.path.split("/")[2]]
                    cuerpo = {"State": c["State"], "RestartCount": 0,
                              "Config": {"Image": "ejemplo:1"}}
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


def contenedor(servicio: str, estado: dict, proyecto: str = "p", oneoff: str = "False",
               depende_de: str = "") -> dict:
    return {"Labels": {"com.docker.compose.project": proyecto,
                       "com.docker.compose.service": servicio,
                       "com.docker.compose.depends_on": depende_de,
                       "com.docker.compose.oneoff": oneoff},
            "State": estado}
