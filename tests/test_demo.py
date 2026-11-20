import shutil
import unittest

from centinela import demo
from centinela.almacen import GLOBAL
from centinela.config import cargar
from centinela.monitor import Monitor


class TestDemo(unittest.TestCase):
    def test_la_demo_arranca_con_historial_y_un_incidente_en_curso(self):
        rutas, almacen, simular = demo.preparar()
        self.addCleanup(shutil.rmtree, rutas.config.parent)
        self.addCleanup(almacen.cerrar)
        self.assertEqual(len(cargar(rutas).apps), len(demo.APPS))
        monitor = Monitor(rutas, almacen, ejecutar=simular)
        monitor.ronda()
        self.assertEqual(monitor.instantanea()["fallan"], ["Documentación/web"])
        disp = almacen.disponibilidad([GLOBAL], 0)[GLOBAL]
        self.assertTrue(0.99 < disp < 1)


if __name__ == "__main__":
    unittest.main()
