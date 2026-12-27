import base64
import hashlib
import hmac
import json
import time
import unittest
from unittest import mock

from centinela.pases import CABECERA

from .test_web import ConServidor

SECRETO = "un-secreto-de-pruebas-de-más-de-32-letras"
TIMON = {"Origin": "https://timon.ejemplo.com"}


def firmar(destino: str, secreto: str = SECRETO, cabecera: str = CABECERA, **cambios) -> str:
    """Un pase como los de Timón."""
    ahora = int(time.time())
    datos = {"iss": "timon", "aud": destino, "iat": ahora, "exp": ahora + 60, "jti": str(time.time_ns()), **cambios}
    cuerpo = f"{cabecera}.{_b64(json.dumps(datos).encode())}"
    return f"{cuerpo}.{_b64(hmac.new(secreto.encode(), cuerpo.encode(), hashlib.sha256).digest())}"


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


class TestPases(ConServidor):
    def setUp(self):
        super().setUp()
        self.fichero = self.rutas.datos / "timon"
        self.fichero.write_text(SECRETO + "\n")
        self.origen = f"http://127.0.0.1:{self.srv.server_port}"

    def traer(self, pase, **cabeceras):
        return self.c.post("/entrar/timon", {"pase": pase}, cabeceras={**TIMON, **cabeceras})

    def test_un_pase_bueno_abre_la_sesion(self):
        codigo, texto, r = self.traer(firmar(self.origen))
        self.assertEqual(codigo, 200)
        self.assertIn('content="0;url=/"', texto)
        self.assertIn("SameSite=Strict", r.getheader("Set-Cookie"))
        self.assertEqual(self.c.get("/nueva-pagina")[0], 200)

    def test_con_la_sesion_abierta_no_se_crea_otra(self):
        self.c.entrar()
        codigo, _, r = self.traer(firmar(self.origen))
        self.assertEqual((codigo, r.getheader("Set-Cookie")), (200, None))

    def test_tras_un_proxy_https(self):
        _, _, r = self.traer(firmar("https://centinela.ejemplo.com"), **{
            "Host": "centinela.ejemplo.com", "X-Forwarded-Proto": "https"})
        self.assertIn("Secure", r.getheader("Set-Cookie"))

    def test_lo_que_no_vale(self):
        ahora = int(time.time())
        usado = firmar(self.origen)
        self.traer(usado)
        self.c.cookie = ""
        casos = {
            "usado": usado,
            "otro secreto": firmar(self.origen, "otro-secreto-de-pruebas-de-más-de-32-letras"),
            "otra app": firmar("https://otra.ejemplo.com"),
            "no lo firma Timón": firmar(self.origen, iss="otro"),
            "caducado": firmar(self.origen, iat=ahora - 90, exp=ahora - 30),
            "dura demasiado": firmar(self.origen, exp=ahora + 3600),
            "del futuro": firmar(self.origen, iat=ahora + 300, exp=ahora + 360),
            "de antes de arrancar": firmar(self.origen, iat=ahora - 50, exp=ahora + 10),
            "otra cabecera": firmar(self.origen, cabecera=_b64(b'{"alg":"none"}')),
            "sin firma": firmar(self.origen).rpartition(".")[0] + ".",
            "vacío": "",
            "basura": "ñ.ñ.ñ",
        }
        for nombre, pase in casos.items():
            with self.subTest(nombre), self.assertLogs("centinela", "WARNING"):
                codigo, texto, r = self.traer(pase)
                self.assertEqual((codigo, r.getheader("Set-Cookie")), (403, None))
                self.assertIn("Este pase ya no vale", texto)
                self.assertIn('name="clave"', texto)  # se puede entrar con la clave ahí mismo

    def test_sin_secreto_no_se_acepta_ninguno(self):
        for contenido in (None, "", "corto"):
            with self.subTest(contenido):
                self.fichero.unlink(missing_ok=True)
                if contenido is not None:
                    self.fichero.write_text(contenido)
                    with self.assertLogs("centinela", "ERROR"):
                        self.assertEqual(self.traer(firmar(self.origen, contenido))[0], 404)
                else:
                    self.assertEqual(self.traer(firmar(self.origen, ""))[0], 404)

    def test_no_abre_la_puerta_a_otros_formularios(self):
        self.assertEqual(self.c.post("/entrar", {"clave": "x"}, cabeceras=TIMON)[0], 403)
        self.assertEqual(self.c.get("/entrar/timon")[0], 405)

    def test_un_pase_caducado_se_olvida(self):
        pases = self.srv.auth.pases
        pases.comprobar(firmar(self.origen), self.origen.removeprefix("http://"))
        self.assertEqual(len(pases._usados), 1)
        with mock.patch("centinela.pases.time.time", return_value=time.time() + 300):
            ahora = int(time.time())
            pases.comprobar(firmar(self.origen, iat=ahora, exp=ahora + 60), self.origen.removeprefix("http://"))
        self.assertEqual(len(pases._usados), 1)


class TestSinClave(ConServidor):
    con_clave = False

    def test_hace_falta_una_clave_puesta(self):
        (self.rutas.datos / "timon").write_text(SECRETO)
        codigo, _, r = self.c.post("/entrar/timon", {"pase": firmar(f"http://127.0.0.1:{self.srv.server_port}")})
        self.assertEqual((codigo, r.getheader("Location"), r.getheader("Set-Cookie")), (303, "/entrar", None))


if __name__ == "__main__":
    unittest.main()
