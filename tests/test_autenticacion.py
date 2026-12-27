import contextlib
import hashlib
import io
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from centinela import autenticacion
from centinela.__main__ import main
from centinela.almacen import Almacen
from centinela.autenticacion import DURACION_SESION, SIN_USO, Autenticacion, Saturado, red

from . import utilidades  # noqa: F401  (abarata el hash)

CLAVE = "una-clave-bien-larga"


class TestAutenticacion(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.dir = Path(carpeta.name)
        self.almacen = Almacen(self.dir / "centinela.db")
        self.addCleanup(self.almacen.cerrar)
        self.auth = Autenticacion(self.dir, self.almacen)

    def test_clave(self):
        self.assertFalse(self.auth.hay_clave())
        self.assertFalse(self.auth.comprobar_clave("lo-que-sea"))
        for mala in ("corta", "quince-letras-x", "a" * 40):
            with self.assertRaises(ValueError):
                self.auth.fijar_clave(mala)
        self.auth.fijar_clave(CLAVE)
        self.assertTrue(self.auth.comprobar_clave(CLAVE))
        self.assertFalse(self.auth.comprobar_clave("otra-clave-bien-larga"))
        self.assertEqual(os.stat(self.dir / "clave").st_mode & 0o777, 0o600)
        self.assertNotIn(CLAVE, (self.dir / "clave").read_text())

    def test_una_clave_de_antes_sigue_valiendo(self):
        sal = bytes(16)
        valor = hashlib.scrypt(b"diez-letra", salt=sal, n=2**14, r=8, p=1, dklen=32)
        (self.dir / "clave").write_text(f"scrypt$16384$8$1${sal.hex()}${valor.hex()}\n")
        self.assertTrue(self.auth.comprobar_clave("diez-letra"))

    def test_solo_se_comprueban_dos_a_la_vez(self):
        self.auth.fijar_clave(CLAVE)
        ocupadas = threading.BoundedSemaphore(1)
        ocupadas.acquire()
        with mock.patch.multiple(autenticacion, _PLAZAS=ocupadas, ESPERA_PLAZA=0), self.assertRaises(Saturado):
            self.auth.comprobar_clave(CLAVE)

    def test_sesiones(self):
        self.assertFalse(self.auth.sesion_valida(self.auth.crear_sesion()))  # sin clave, nada
        self.auth.fijar_clave(CLAVE)
        sesion = self.auth.crear_sesion("203.0.113.7", "Firefox")
        self.assertTrue(self.auth.sesion_valida(sesion))
        for mala in (None, "", "basura", sesion[:-1] + ("0" if sesion[-1] != "0" else "1")):
            with self.subTest(mala):
                self.assertFalse(self.auth.sesion_valida(mala))
        self.assertEqual([(s.ip, s.agente) for s in self.auth.sesiones()], [("203.0.113.7", "Firefox")])
        self.assertNotIn(sesion.encode(), b"".join(p.read_bytes() for p in self.dir.glob("centinela.db*")))

    def test_cerrar_sesiones(self):
        self.auth.fijar_clave(CLAVE)
        una, otra, tercera = (self.auth.crear_sesion() for _ in range(3))
        self.auth.cerrar_sesion(una)
        self.assertEqual([self.auth.sesion_valida(s) for s in (una, otra, tercera)], [False, True, True])
        self.assertEqual(self.auth.cerrar_sesiones(), 2)
        self.assertFalse(self.auth.sesion_valida(otra))

    def test_cambiar_la_clave_cierra_las_sesiones(self):
        self.auth.fijar_clave(CLAVE)
        sesion = self.auth.crear_sesion()
        self.auth.fijar_clave("otra-clave-bien-larga")
        self.assertFalse(self.auth.sesion_valida(sesion))
        # También si la cambia otro proceso y la sesión sigue en la base de datos.
        sesion = self.auth.crear_sesion()
        texto = (self.dir / "clave").read_text()
        (self.dir / "clave").write_text(texto.replace("$8$1$", "$8$2$"))
        self.assertFalse(self.auth.sesion_valida(sesion))

    def test_las_sesiones_caducan(self):
        self.auth.fijar_clave(CLAVE)
        sesion = self.auth.crear_sesion()
        inicio = ahora = int(time.time())
        with mock.patch("time.time", side_effect=lambda: ahora):
            # Usándola cada seis días, no pasa de los treinta.
            for ahora in range(inicio, inicio + DURACION_SESION, 6 * 86400):
                self.assertTrue(self.auth.sesion_valida(sesion))
            ahora = inicio + DURACION_SESION + 1
            self.assertFalse(self.auth.sesion_valida(sesion))
            sesion = self.auth.crear_sesion()
            ahora += SIN_USO + 1
            self.assertFalse(self.auth.sesion_valida(sesion))

    def test_ordenes_de_la_terminal(self):
        def orden(*args):
            with contextlib.redirect_stdout(io.StringIO()) as salida, contextlib.redirect_stderr(salida):
                codigo = main(["--config-dir", str(self.dir / "config"), "--data-dir", str(self.dir), *args])
            return codigo, salida.getvalue()

        with mock.patch("getpass.getpass", return_value="corta"):
            self.assertEqual(orden("clave")[0], 1)
        with mock.patch("getpass.getpass", return_value=CLAVE):
            self.assertEqual(orden("clave")[0], 0)
        self.assertEqual(orden("sesiones"), (0, "No hay sesiones abiertas.\n"))
        sesion = self.auth.crear_sesion("203.0.113.7", "Firefox")
        self.assertIn("desde 203.0.113.7", orden("sesiones")[1])
        self.assertIn("1", orden("sesiones", "--cerrar")[1])
        self.assertFalse(self.auth.sesion_valida(sesion))
        self.assertEqual((self.dir / "config").stat().st_mode & 0o777, 0o700)

    def test_csrf(self):
        self.auth.fijar_clave(CLAVE)
        sesion = self.auth.crear_sesion()
        token = self.auth.token_csrf(sesion)
        self.assertTrue(self.auth.csrf_valido(sesion, token))
        self.assertFalse(self.auth.csrf_valido(self.auth.crear_sesion(), token))
        self.assertFalse(self.auth.csrf_valido(sesion, None))

    def test_red(self):
        for ip, esperada in (("203.0.113.7", "203.0.113.7"), ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
                             ("::ffff:203.0.113.7", "203.0.113.7"), ("vete a saber", "desconocida")):
            self.assertEqual(red(ip), esperada)


if __name__ == "__main__":
    unittest.main()
