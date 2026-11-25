import time
import unittest
from datetime import date, datetime, timedelta

from centinela.almacen import GLOBAL, RETENCION_MUESTRAS, Almacen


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

    def test_por_horas(self):
        hora = 1_800_000_000 - 1_800_000_000 % 3600
        ahora = hora + 1800
        self.a.registrar(ahora, [("x", True, None, "")])               # tramo actual
        self.a.registrar(hora - 3600 + 5, [("x", False, None, "")])    # hace una hora
        self.a.registrar(hora - 3 * 3600, [("x", True, None, "")])     # fuera de 3 tramos
        serie = self.a.por_horas(["x"], 3, ahora=ahora)["x"]
        self.assertEqual([t for t, _ in serie], [hora - 7200, hora - 3600, hora])
        self.assertEqual([r for _, r in serie], [None, 0.0, 1.0])
        # Tramos de dos horas: el último acaba al terminar la hora actual.
        serie = self.a.por_horas(["x"], 2, horas=2, ahora=ahora)["x"]
        self.assertEqual(serie, [(hora - 3 * 3600, 1.0), (hora - 3600, 0.5)])
        self.assertEqual(self.a.por_horas([], 3), {})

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
        self.a.abrir_incidente("x/api", self.ahora - 60, "HTTP 500")
        self.assertEqual([i.clave for i in self.a.incidentes(solo_abiertos=True)], ["x/api"])
        self.assertEqual(self.a.incidentes(["x/web"], solo_abiertos=True), [])

    def test_paradas_y_su_causa(self):
        t = 1_800_000_000
        for ts in (t, t + 30, t + 1000, t + 1030, t + 5000, t + 5030, t + 9000):
            self.a.registrar(ts, [(GLOBAL, True, None, "")])
        # Tras el primer hueco, el servidor se había encendido dentro de él;
        # tras el segundo, seguía encendido desde antes: solo se paró Centinela.
        self.a.registrar_arranque(t + 995, t + 900)
        self.a.registrar_arranque(t + 4990, t - 50_000)
        paradas = self.a.paradas(t - 10, minimo=120)
        self.assertEqual([(p.inicio, p.fin, p.causa) for p in paradas],
                         [(t + 5030, t + 9000, "desconocida"),
                          (t + 1030, t + 5000, "centinela"),
                          (t + 30, t + 1000, "apagado")])
        self.assertEqual(paradas[2].duracion, 970)
        self.assertEqual(self.a.paradas(t + 5000, minimo=120)[0].inicio, t + 5030)
        self.assertEqual(self.a.primera_ronda(), t)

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
