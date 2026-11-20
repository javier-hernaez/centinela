import time
import unittest
from datetime import date, datetime, timedelta

from centinela.almacen import RETENCION_MUESTRAS, Almacen


class TestAlmacen(unittest.TestCase):
    def setUp(self):
        self.a = Almacen(":memory:")
        self.addCleanup(self.a.cerrar)
        self.ahora = int(time.time())

    def test_disponibilidad(self):
        for i in range(10):
            self.a.registrar(self.ahora - i * 30, [("x/web", i != 3, 100, "")])
        self.assertAlmostEqual(self.a.disponibilidad(["x/web"], self.ahora - 3600)["x/web"], 0.9)
        self.assertIsNone(self.a.disponibilidad(["nada"], self.ahora - 3600)["nada"])
        self.assertEqual(self.a.disponibilidad([], 0), {})

    def test_por_dias_en_hora_local(self):
        hoy = date.today()
        mediodia_ayer = int(datetime.combine(hoy - timedelta(days=1),
                                             datetime.min.time()).timestamp()) + 12 * 3600
        self.a.registrar(mediodia_ayer, [("x", True, None, "")])
        self.a.registrar(mediodia_ayer + 60, [("x", False, None, "")])
        serie = self.a.por_dias(["x"], 3, hoy)["x"]
        self.assertEqual([d for d, _ in serie], [hoy - timedelta(days=2), hoy - timedelta(days=1), hoy])
        self.assertEqual([r for _, r in serie], [None, 0.5, None])

    def test_latencias_y_resumen(self):
        for i, ms in enumerate([10, 20, 30, 40, 1000]):
            self.a.registrar(self.ahora - 600 + i * 60, [("x", True, ms, "")])
        self.a.registrar(self.ahora - 60, [("x", False, None, "HTTP 500")])
        resumen = self.a.resumen_latencia("x", self.ahora - 3600)
        self.assertEqual(resumen, {"media": 220, "p50": 30, "p95": 1000, "max": 1000})
        serie = self.a.latencias("x", self.ahora - 3600, puntos=12)
        self.assertEqual(len(serie), 12)
        self.assertTrue(any(v is not None for _, v in serie))
        self.assertIsNone(self.a.resumen_latencia("otra", 0))

    def test_incidentes(self):
        self.a.abrir_incidente("x/web", self.ahora - 300, "HTTP 502")
        self.assertEqual(list(self.a.incidentes_abiertos()), ["x/web"])
        self.a.cerrar_incidente("x/web", self.ahora)
        self.assertEqual(self.a.incidentes_abiertos(), {})
        [inc] = self.a.incidentes(["x/web"])
        self.assertEqual((inc.detalle, inc.duracion), ("HTTP 502", 300))
        self.assertEqual(self.a.incidentes([]), [])

    def test_fallos_recientes_y_purga(self):
        viejo = self.ahora - RETENCION_MUESTRAS - 3600
        self.a.registrar(viejo, [("x", False, None, "antiguo")])
        self.a.registrar(self.ahora, [("x", False, None, "reciente")])
        self.assertEqual([d for _, d in self.a.fallos_recientes("x")], ["reciente", "antiguo"])
        self.a.purgar(self.ahora)
        self.assertEqual([d for _, d in self.a.fallos_recientes("x")], ["reciente"])
        # Los agregados por hora sobreviven a la purga de muestras.
        self.assertIsNotNone(self.a.disponibilidad(["x"], viejo)["x"])

    def test_funciona_desde(self):
        self.assertIsNone(self.a.funciona_desde("x"))
        self.a.registrar(self.ahora - 5000, [("x", True, None, "")])
        self.assertLessEqual(self.a.funciona_desde("x"), self.ahora - 5000)
        self.a.abrir_incidente("x", self.ahora - 900, "HTTP 500")
        self.a.cerrar_incidente("x", self.ahora - 600)
        self.assertEqual(self.a.funciona_desde("x"), self.ahora - 600)


if __name__ == "__main__":
    unittest.main()
