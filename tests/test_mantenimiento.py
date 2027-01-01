import unittest
from datetime import datetime

from centinela.mantenimiento import leer

# 2026-12-21 es lunes.
LUNES, MARTES, SABADO, DOMINGO = 21, 22, 26, 27


def activa(ventana: str, dia: int, hora: int, minuto: int = 0) -> bool:
    return leer(ventana).activa(datetime(2026, 12, dia, hora, minuto))


class TestVentanas(unittest.TestCase):
    def test_todos_los_dias_y_sin_incluir_el_final(self):
        self.assertTrue(activa("04:00-05:00", LUNES, 4))
        self.assertTrue(activa("4:00 - 5:00", DOMINGO, 4, 59))
        self.assertFalse(activa("04:00-05:00", LUNES, 5))
        self.assertFalse(activa("04:00-05:00", LUNES, 3, 59))

    def test_dias_sueltos_rangos_y_listas(self):
        self.assertTrue(activa("dom 06:00-08:00", DOMINGO, 7))
        self.assertFalse(activa("dom 06:00-08:00", LUNES, 7))
        self.assertTrue(activa("lun-vie 06:00-08:00", MARTES, 7))
        self.assertFalse(activa("lun-vie 06:00-08:00", SABADO, 7))
        self.assertTrue(activa("Sáb+Dom 06:00-08:00", SABADO, 7))
        # de sábado a lunes, dando la vuelta a la semana
        self.assertTrue(activa("sab-lun 06:00-08:00", LUNES, 7))
        self.assertFalse(activa("sab-lun 06:00-08:00", MARTES, 7))

    def test_pasa_de_medianoche(self):
        self.assertTrue(activa("lun 23:30-00:30", LUNES, 23, 45))
        self.assertTrue(activa("lun 23:30-00:30", MARTES, 0, 15))
        self.assertFalse(activa("lun 23:30-00:30", LUNES, 0, 15))
        self.assertTrue(activa("lun 22:00-24:00", LUNES, 23, 59))
        self.assertFalse(activa("lun 22:00-24:00", MARTES, 0))

    def test_el_dia_entero(self):
        for hora in (0, 12, 23):
            self.assertTrue(activa("dom 00:00-24:00", DOMINGO, hora, 59))
            self.assertFalse(activa("dom 00:00-24:00", LUNES, hora))
            self.assertFalse(activa("dom 00:00-24:00", SABADO, hora))

    def test_rechaza_lo_que_no_entiende(self):
        for malo in ("", "04:00", "lunes 04:00-05:00", "25:00-26:00", "04:61-05:00",
                     "04:00-04:00", "00:00-00:00", "24:00-24:00", "lun-xxx 04:00-05:00"):
            with self.subTest(malo), self.assertRaises(ValueError):
                leer(malo)


if __name__ == "__main__":
    unittest.main()
