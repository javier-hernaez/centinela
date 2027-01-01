import io
import os
import socket
import stat
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from centinela.tipos import TIPOS, Campo, Contexto, ErrorValidacion, ejecutar
from centinela.tipos.docker import evaluar_contenedor
from centinela.tipos.http import LIMITE_CUERPO, _leer_cuerpo

from .utilidades import DockerFalso, ServidorDePrueba, contenedor, puerto_cerrado

CTX = Contexto(tiempo_maximo=2, socket_docker="/no/existe.sock")


class TestHttp(unittest.TestCase):
    def setUp(self):
        self.s = ServidorDePrueba()
        self.addCleanup(self.s.cerrar)

    def test_ok_con_datos(self):
        r = ejecutar("http", {"url": self.s.url}, CTX)
        self.assertEqual((r.ok, r.detalle), (True, "HTTP 200"))
        self.assertEqual(r.datos["Código"], "200")
        self.assertIn("Servidor", r.datos)
        self.assertGreaterEqual(r.ms, 0)

    def test_error_http(self):
        self.s.codigo = 503
        r = ejecutar("http", {"url": self.s.url}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "HTTP 503"))

    def test_codigos_y_texto_esperados(self):
        self.s.codigo, self.s.cuerpo = 401, b'{"status": "up"}'
        self.assertTrue(ejecutar("http", {"url": self.s.url, "estado_esperado": [401]}, CTX).ok)
        self.assertTrue(ejecutar("http", {"url": self.s.url, "estado_esperado": [200, 401],
                                          "contiene": '"up"'}, CTX).ok)
        r = ejecutar("http", {"url": self.s.url, "estado_esperado": [401], "contiene": "down"}, CTX)
        self.assertFalse(r.ok)
        self.assertIn("falta el texto", r.detalle)

    def test_valor_en_json(self):
        self.s.cuerpo = b'{"estado": "ok", "listo": true, "servicios": [{"n": 3}]}'
        for campo, valor in (("estado", "ok"), ("listo", "true"), ("servicios.0.n", "3")):
            self.assertTrue(ejecutar("http", {"url": self.s.url, "campo_json": campo, "valor_json": valor}, CTX).ok)
        r = ejecutar("http", {"url": self.s.url, "campo_json": "estado", "valor_json": "bien"}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "HTTP 200, «estado» no vale lo esperado"))
        self.assertEqual(r.datos["«estado»"], "ok")
        for campo in ("servicios.7.n", "servicios.x", "estado.otro", "servicios"):
            self.assertFalse(ejecutar("http", {"url": self.s.url, "campo_json": campo, "valor_json": "3"}, CTX).ok)

    def test_latencia_maxima(self):
        self.assertTrue(ejecutar("http", {"url": self.s.url, "latencia_maxima": 5000}, CTX).ok)
        with mock.patch("centinela.tipos.http.time.monotonic", side_effect=[0, 0, 1.5, 1.5]):
            r = ejecutar("http", {"url": self.s.url, "latencia_maxima": 1000}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "HTTP 200, lenta: 1500 ms (máximo 1000)"))

    def test_certificado_a_punto_de_caducar(self):
        from centinela.tipos import http
        caduca = datetime.now(timezone.utc) + timedelta(days=9, hours=1)
        opciones = {"url": "https://ejemplo.test/", "dias_certificado": 14}
        respuesta = mock.MagicMock(status=200, headers={})
        respuesta.geturl.return_value = opciones["url"]
        respuesta.__enter__.return_value = respuesta
        with mock.patch.object(http, "_leer_certificado", return_value=(caduca, "CA")), \
                mock.patch.object(http, "_cache_tls", {}), \
                mock.patch.object(http.urllib.request, "urlopen", return_value=respuesta):
            r = ejecutar("http", opciones, CTX)
            self.assertEqual((r.ok, r.detalle), (False, "el certificado caduca en 9 días"))
            self.assertTrue(ejecutar("http", {**opciones, "dias_certificado": 7}, CTX).ok)

    def test_condiciones_que_no_tienen_sentido(self):
        url = "https://ejemplo.test/"
        for malo in ({"url": url, "campo_json": "a"}, {"url": url, "latencia_maxima": 0},
                     {"url": "http://ejemplo.test/", "dias_certificado": 14},
                     {"url": url, "verificar_tls": False, "dias_certificado": 14}):
            with self.subTest(malo), self.assertRaises(ErrorValidacion):
                TIPOS["http"].validar_opciones(malo)

    def test_fecha_en_json(self):
        # En UTC, como la comprobación: con la fecha local fallaba entre las 0:00 y la 1:00 o las 2:00.
        hoy = datetime.now(timezone.utc).date()
        hace = lambda dias: (hoy - timedelta(days=dias)).isoformat()
        opciones = {"url": self.s.url, "campo_fecha": "version", "max_dias": 30}
        self.s.cuerpo = ('{"version": "%s"}' % hace(3).replace("-", ".")).encode()
        r = ejecutar("http", opciones, CTX)
        self.assertTrue(r.ok)
        self.assertIn("hace 3 días", r.datos["«version»"])
        self.s.cuerpo = ('{"version": "%s"}' % hace(40).replace("-", ".")).encode()
        r = ejecutar("http", opciones, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "«version» de hace 40 días (máximo 30)"))
        # rutas con puntos y fechas ISO con hora
        self.s.cuerpo = ('{"datos": {"fecha": "%sT10:00:00Z"}}' % hace(1)).encode()
        self.assertTrue(ejecutar("http", {**opciones, "campo_fecha": "datos.fecha"}, CTX).ok)
        for cuerpo in (b"no es json", b'{"version": "estable"}', b'{"otro": 1}', b'{"version": "2026.13.40"}'):
            self.s.cuerpo = cuerpo
            r = ejecutar("http", opciones, CTX)
            self.assertEqual((r.ok, r.detalle), (False, "HTTP 200, sin fecha en «version»"))

    def test_fecha_del_futuro(self):
        opciones = {"url": self.s.url, "campo_fecha": "version", "max_dias": 30}
        self.s.cuerpo = b'{"version": "2999-01-01"}'
        r = ejecutar("http", opciones, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "«version» tiene una fecha del futuro"))

    def test_una_respuesta_a_cuentagotas_no_bloquea_la_ronda(self):
        class Goteo(io.RawIOBase):
            leidos = 0

            def read1(self, _n):
                self.leidos += 1
                time.sleep(0.05)
                return b"."

        goteo = Goteo()
        with self.assertRaises(TimeoutError):
            _leer_cuerpo(goteo, 0.3)
        self.assertLess(goteo.leidos, 20)

    def test_un_cuerpo_largo_se_lee_hasta_el_limite(self):
        self.s.cuerpo = b"x" * (LIMITE_CUERPO - 3) + b"fin" + b"mas"
        self.assertTrue(ejecutar("http", {"url": self.s.url, "contiene": "fin"}, CTX).ok)
        self.assertFalse(ejecutar("http", {"url": self.s.url, "contiene": "mas"}, CTX).ok)

    def test_fecha_necesita_los_dos_campos(self):
        with self.assertRaises(ErrorValidacion):
            TIPOS["http"].validar_opciones({"url": "https://x.example/", "campo_fecha": "f"})
        with self.assertRaises(ErrorValidacion):
            TIPOS["http"].validar_opciones({"url": "https://x.example/", "campo_fecha": "f", "max_dias": 0})

    def test_conexion_rechazada_sin_revelar_la_direccion(self):
        r = ejecutar("http", {"url": f"http://127.0.0.1:{puerto_cerrado()}/"}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "conexión rechazada"))


class TestTcp(unittest.TestCase):
    def test_abierto_y_cerrado(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            self.assertTrue(ejecutar("tcp", {"host": "127.0.0.1", "puerto": s.getsockname()[1]},
                                     CTX).ok)
        self.assertFalse(ejecutar("tcp", {"host": "127.0.0.1", "puerto": puerto_cerrado()}, CTX).ok)


class TestSystemd(unittest.TestCase):
    """Usa un `systemctl` falso en el PATH para no depender del equipo."""

    def systemctl(self, salida: str, codigo: int = 0):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ruta = Path(carpeta.name) / "systemctl"
        ruta.write_text(f"#!/bin/sh\ncat <<'FIN'\n{salida}\nFIN\nexit {codigo}\n")
        ruta.chmod(ruta.stat().st_mode | stat.S_IEXEC)
        parche = mock.patch.dict(os.environ, {"PATH": f"{carpeta.name}:/usr/bin:/bin"})
        parche.start()
        self.addCleanup(parche.stop)

    def test_activa(self):
        self.systemctl("LoadState=loaded\nActiveState=active\nSubState=running\n"
                       "ActiveEnterTimestamp=Fri 2026-11-20 17:49:36 CET\nNRestarts=2")
        r = ejecutar("systemd", {"unidad": "x.service"}, CTX)
        self.assertEqual((r.ok, r.detalle), (True, "unidad active"))
        self.assertEqual(r.datos["Reinicios"], "2")
        self.assertEqual(r.datos["Activa desde"], "2026-11-20 17:49")

    def test_parada_o_inexistente(self):
        self.systemctl("LoadState=loaded\nActiveState=failed\nSubState=failed")
        self.assertEqual(ejecutar("systemd", {"unidad": "x"}, CTX).detalle, "unidad failed")
        self.systemctl("LoadState=not-found\nActiveState=inactive")
        self.assertEqual(ejecutar("systemd", {"unidad": "x"}, CTX).detalle, "la unidad no existe")

    def test_sin_systemd(self):
        with mock.patch.dict(os.environ, {"PATH": "/no/existe"}):
            r = ejecutar("systemd", {"unidad": "x"}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "systemd no está disponible en este equipo"))


class TestDocker(unittest.TestCase):
    def ctx(self, contenedores):
        d = DockerFalso(contenedores)
        self.addCleanup(d.cerrar)
        return Contexto(2, d.ruta)

    def test_evaluar_contenedor(self):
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

    def test_proyecto_sano_ignora_los_run_sueltos(self):
        ctx = self.ctx({
            "a1": contenedor("app", {"Status": "running", "Health": {"Status": "healthy"}}),
            "w1": contenedor("worker", {"Status": "running"}),
            "x1": contenedor("migrar", {"Status": "exited", "ExitCode": 0}, oneoff="True"),
        })
        r = ejecutar("docker", {"proyecto": "p"}, ctx)
        self.assertEqual((r.ok, r.detalle), (True, "2 contenedores en marcha"))
        self.assertEqual(set(r.datos), {"app", "worker"})

    def test_proyecto_con_un_servicio_caido(self):
        ctx = self.ctx({
            "a1": contenedor("app", {"Status": "running"}),
            "w1": contenedor("worker", {"Status": "exited", "ExitCode": 1}),
        })
        r = ejecutar("docker", {"proyecto": "p"}, ctx)
        self.assertEqual((r.ok, r.detalle), (False, "worker: exited (código 1)"))
        self.assertTrue(ejecutar("docker", {"proyecto": "p", "ignorar": ["worker"]}, ctx).ok)

    def test_echa_en_falta_los_servicios_sin_contenedor(self):
        marcha = {"Status": "running"}
        ctx = self.ctx({
            "a1": contenedor("app", marcha, depende_de="db:service_healthy:false,migrar:service_completed_successfully:false"),
            "w1": contenedor("worker", marcha, depende_de="app:service_started:false"),
        })
        r = ejecutar("docker", {"proyecto": "p"}, ctx)
        self.assertEqual((r.ok, r.detalle), (False, "db: no existe"))
        self.assertEqual(set(r.datos), {"app", "db", "worker"})
        self.assertTrue(ejecutar("docker", {"proyecto": "p", "ignorar": ["db"]}, ctx).ok)
        # del que no depende nadie hay que decirlo
        r = ejecutar("docker", {"proyecto": "p", "ignorar": ["db"], "servicios": ["worker", "copias"]}, ctx)
        self.assertEqual((r.ok, r.detalle), (False, "copias: no existe"))

    def test_servicios_que_no_pueden_faltar_solo_con_proyecto(self):
        for malo in ({"contenedor": "x", "servicios": ["a"]},
                     {"proyecto": "p", "servicios": ["a"], "ignorar": ["a"]}):
            with self.subTest(malo), self.assertRaises(ErrorValidacion):
                TIPOS["docker"].validar_opciones(malo)

    def test_proyecto_sin_contenedores(self):
        r = ejecutar("docker", {"proyecto": "p"}, self.ctx({}))
        self.assertEqual((r.ok, r.detalle), (False, "no hay contenedores del proyecto"))

    def test_contenedor_por_nombre(self):
        ctx = self.ctx({"web": contenedor("web", {"Status": "running"})})
        r = ejecutar("docker", {"contenedor": "web"}, ctx)
        self.assertTrue(r.ok)
        self.assertIn("ejemplo:1", r.datos["Contenedor"])
        r = ejecutar("docker", {"contenedor": "otro"}, ctx)
        self.assertEqual((r.ok, r.detalle), (False, "el contenedor no existe"))

    def test_sin_docker(self):
        self.assertFalse(ejecutar("docker", {"proyecto": "p"}, CTX).ok)


class TestCampos(unittest.TestCase):
    def test_desde_formulario(self):
        self.assertEqual(Campo("x", "X", "entero").desde_formulario(" 42 "), 42)
        self.assertIsNone(Campo("x", "X", "entero").desde_formulario(""))
        self.assertEqual(Campo("x", "X", "lista_enteros").desde_formulario("200, 401"), [200, 401])
        self.assertEqual(Campo("x", "X", "lista_texto").desde_formulario("a, b,"), ["a", "b"])
        self.assertTrue(Campo("x", "X", "booleano").desde_formulario("on"))
        self.assertFalse(Campo("x", "X", "booleano").desde_formulario(None))
        with self.assertRaises(ErrorValidacion):
            Campo("x", "X", "entero").desde_formulario("mil")

    def test_todos_los_tipos_se_describen_bien(self):
        for tipo in TIPOS.values():
            with self.subTest(tipo.nombre):
                self.assertTrue(tipo.titulo and tipo.descripcion and tipo.campos)
                self.assertEqual(len({c.nombre for c in tipo.campos}), len(tipo.campos))


if __name__ == "__main__":
    unittest.main()


class TestFichero(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.ruta = Path(carpeta.name) / "estado.json"

    def escribir(self, texto: str, horas_atras: float = 0) -> None:
        self.ruta.write_text(texto)
        momento = time.time() - horas_atras * 3600
        os.utime(self.ruta, (momento, momento))

    def test_reciente_con_datos_del_json(self):
        self.escribir('{"resultado": "ok", "Copiado": "5 GB", "ficheros": 120, "lista": [1]}', 3)
        r = ejecutar("fichero", {"ruta": str(self.ruta), "contiene": '"resultado": "ok"'}, CTX)
        self.assertEqual((r.ok, r.detalle), (True, "actualizado hace 3 h"))
        self.assertEqual(r.datos["Copiado"], "5 GB")
        self.assertEqual(r.datos["ficheros"], "120")
        self.assertNotIn("lista", r.datos)
        self.assertIn("Modificado", r.datos)

    def test_viejo(self):
        self.escribir("hecho", 30)
        r = ejecutar("fichero", {"ruta": str(self.ruta)}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "sin actualizar desde hace 30 h"))
        self.assertTrue(ejecutar("fichero", {"ruta": str(self.ruta), "horas_maximas": 36}, CTX).ok)
        self.escribir("hecho", 24 * 5)
        r = ejecutar("fichero", {"ruta": str(self.ruta)}, CTX)
        self.assertEqual(r.detalle, "sin actualizar desde hace 5 días")

    def test_una_fecha_del_futuro_no_es_reciente(self):
        self.escribir("hecho", -48)
        r = ejecutar("fichero", {"ruta": str(self.ruta)}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "con fecha del futuro"))
        self.escribir("hecho", -0.05)   # tres minutos: los relojes no van clavados
        self.assertTrue(ejecutar("fichero", {"ruta": str(self.ruta)}, CTX).ok)

    def test_falta_el_texto(self):
        self.escribir('{"resultado": "error"}')
        r = ejecutar("fichero", {"ruta": str(self.ruta), "contiene": '"resultado": "ok"'}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "falta el texto esperado"))
        self.assertEqual(r.datos["resultado"], "error")

    def test_no_existe_sin_revelar_la_ruta(self):
        r = ejecutar("fichero", {"ruta": str(self.ruta)}, CTX)
        self.assertEqual((r.ok, r.detalle), (False, "no encontrado"))

    def test_validacion(self):
        with self.assertRaises(ErrorValidacion):
            TIPOS["fichero"].validar_opciones({"ruta": "x", "horas_maximas": 0})
        with self.assertRaises(ErrorValidacion):
            TIPOS["fichero"].validar_opciones({"horas_maximas": 5})
