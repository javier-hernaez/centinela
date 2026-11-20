import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from centinela.autenticacion import Autenticacion


class TestAutenticacion(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.dir = Path(carpeta.name)
        self.auth = Autenticacion(self.dir)

    def test_clave(self):
        self.assertFalse(self.auth.hay_clave())
        self.assertFalse(self.auth.comprobar_clave("lo-que-sea"))
        with self.assertRaises(ValueError):
            self.auth.fijar_clave("corta")
        self.auth.fijar_clave("una-clave-larga")
        self.assertTrue(self.auth.comprobar_clave("una-clave-larga"))
        self.assertFalse(self.auth.comprobar_clave("otra-clave-larga"))
        self.assertEqual(os.stat(self.dir / "clave").st_mode & 0o777, 0o600)
        self.assertNotIn("una-clave-larga", (self.dir / "clave").read_text())

    def test_sesiones(self):
        self.assertFalse(self.auth.sesion_valida(self.auth.crear_sesion()))  # sin clave, nada
        self.auth.fijar_clave("una-clave-larga")
        sesion = self.auth.crear_sesion()
        self.assertTrue(self.auth.sesion_valida(sesion))
        self.assertEqual(os.stat(self.dir / "secreto").st_mode & 0o777, 0o600)
        for mala in (None, "", "basura", sesion[:-1] + ("0" if sesion[-1] != "0" else "1"),
                     "9999999999.abc." + sesion.rsplit(".", 1)[1]):
            with self.subTest(mala):
                self.assertFalse(self.auth.sesion_valida(mala))

    def test_cambiar_la_clave_cierra_las_sesiones(self):
        self.auth.fijar_clave("una-clave-larga")
        sesion = self.auth.crear_sesion()
        self.auth.fijar_clave("otra-clave-larga")
        self.assertFalse(self.auth.sesion_valida(sesion))

    def test_sesion_caducada(self):
        self.auth.fijar_clave("una-clave-larga")
        sesion = self.auth.crear_sesion()
        with mock.patch("centinela.autenticacion.time.time", return_value=4e9):
            self.assertFalse(self.auth.sesion_valida(sesion))

    def test_csrf(self):
        self.auth.fijar_clave("una-clave-larga")
        sesion = self.auth.crear_sesion()
        token = self.auth.token_csrf(sesion)
        self.assertTrue(self.auth.csrf_valido(sesion, token))
        self.assertFalse(self.auth.csrf_valido(self.auth.crear_sesion(), token))
        self.assertFalse(self.auth.csrf_valido(sesion, None))


if __name__ == "__main__":
    unittest.main()
