import time
import unittest

from centinela.almacen import Almacen
from centinela.monitor import Monitor
from centinela.tipos import Resultado

from .utilidades import ConInstancia

WEB = """
nombre = "Web"
[[comprobacion]]
nombre = "salud"
tipo = "http"
url = "http://web/"
"""

OTRA = """
nombre = "Otra"
activa = {activa}
[[comprobacion]]
tipo = "tcp"
host = "otra"
puerto = 1
"""


class Falso:
    """Sustituye a las comprobaciones reales: falla lo que diga `fallan`."""

    def __init__(self):
        self.fallan: set[str] = set()
        self.llamadas: list[str] = []

    def __call__(self, tipo, opciones, ctx):
        objetivo = opciones.get("url") or opciones.get("host")
        self.llamadas.append(objetivo)
        if objetivo in self.fallan:
            return Resultado(False, "HTTP 500", 3)
        return Resultado(True, "HTTP 200", 3)


class TestMonitor(ConInstancia):
    def setUp(self):
        super().setUp()
        self.escribir_app("web", WEB)
        self.escribir_app("otra", OTRA.format(activa="true"))
        self.almacen = Almacen(self.rutas.base_de_datos)
        self.addCleanup(self.almacen.cerrar)
        self.falso = Falso()
        self.m = Monitor(self.rutas, self.almacen, ejecutar=self.falso)

    def test_antes_de_la_primera_ronda_no_da_ok(self):
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "fallo")
        self.assertIn("el monitor no completa rondas de comprobación", e["avisos"])

    def test_todo_bien_y_se_guarda_el_historial(self):
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual((e["estado"], e["fallan"]), ("ok", []))
        self.assertEqual([a["estado"] for a in e["apps"]], ["ok", "ok"])
        disp = self.almacen.disponibilidad(["web/salud", "web", "*"], 0)
        self.assertEqual(disp, {"web/salud": 1.0, "web": 1.0, "*": 1.0})

    def test_un_fallo_aislado_no_alerta_y_dos_seguidos_abren_incidente(self):
        self.falso.fallan = {"http://web/"}
        self.m.ronda()
        self.assertEqual(self.m.instantanea()["estado"], "ok")
        self.assertEqual(self.almacen.incidentes_abiertos(), {})

        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual((e["estado"], e["fallan"]), ("fallo", ["Web/salud"]))
        self.assertEqual(list(self.almacen.incidentes_abiertos()), ["web/salud"])

        self.falso.fallan = set()
        self.m.ronda()
        self.assertEqual(self.m.instantanea()["estado"], "ok")
        [inc] = self.almacen.incidentes(["web/salud"])
        self.assertIsNotNone(inc.fin)

    def rondas(self, patron):
        """Una ronda por letra: «F» falla, «.» responde."""
        for letra in patron:
            self.falso.fallan = {"http://web/"} if letra == "F" else set()
            self.m.ronda()

    def test_lo_que_falla_a_ratos_tambien_abre_incidente(self):
        self.rondas("F.F.F.F.")
        self.assertEqual(self.m.instantanea()["estado"], "ok")
        self.rondas("F")
        self.assertEqual(self.m.instantanea()["fallan"], ["Web/salud"])
        self.rondas(".")        # acertar una vez no lo arregla
        e = self.m.instantanea()
        self.assertEqual(e["fallan"], ["Web/salud"])
        self.assertEqual(self.m.seguimiento("web/salud").resultado.detalle, "falla a ratos: HTTP 500")
        self.rondas("...")
        self.assertEqual(self.m.instantanea()["estado"], "fallo")
        self.rondas(".")
        self.assertEqual(self.m.instantanea()["estado"], "ok")
        [inc] = self.almacen.incidentes(["web/salud"])
        self.assertEqual(inc.detalle, "falla a ratos: HTTP 500")
        self.assertIsNotNone(inc.fin)

    def test_fallos_sueltos_muy_separados_no_abren_incidente(self):
        self.rondas("F..." * 8)
        self.assertEqual(self.almacen.incidentes(["web/salud"]), [])

    def test_una_caida_normal_se_cierra_con_el_primer_acierto(self):
        self.rondas("FFFFFFFF")
        self.assertEqual(self.m.instantanea()["estado"], "fallo")
        self.rondas(".")
        self.assertEqual(self.m.instantanea()["estado"], "ok")
        self.rondas("F.")       # lo de antes ya no cuenta
        self.assertEqual(self.m.instantanea()["estado"], "ok")

    def test_lo_que_falla_a_ratos_sobrevive_a_un_reinicio(self):
        self.rondas("F.F.F.F.F")
        self.m = Monitor(self.rutas, self.almacen, ejecutar=self.falso)
        self.rondas(".")
        self.assertEqual(self.m.seguimiento("web/salud").resultado.detalle, "falla a ratos: HTTP 500")
        self.rondas("....")
        self.assertEqual(self.almacen.incidentes_abiertos(), {})

    def test_el_incidente_sobrevive_a_un_reinicio(self):
        self.falso.fallan = {"http://web/"}
        self.m.ronda()
        self.m.ronda()
        inicio = self.almacen.incidentes_abiertos()["web/salud"].inicio

        nuevo = Monitor(self.rutas, self.almacen, ejecutar=self.falso)
        nuevo.ronda()  # sigue fallando: no se abre otro incidente
        self.assertEqual(nuevo.instantanea()["fallan"], ["Web/salud"])
        self.assertEqual(len(self.almacen.incidentes(["web/salud"])), 1)
        self.assertEqual(self.almacen.incidentes_abiertos()["web/salud"].inicio, inicio)

    def test_desactivar_en_caliente_cierra_su_incidente(self):
        self.falso.fallan = {"otra"}
        self.m.ronda()
        self.m.ronda()
        self.assertEqual(self.m.instantanea()["fallan"], ["Otra/tcp"])

        self.escribir_app("otra", OTRA.format(activa="false"))
        self.m.recargar()
        self.falso.llamadas.clear()
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual(e["estado"], "ok")
        self.assertEqual({a["nombre"]: a["estado"] for a in e["apps"]}["Otra"], "desactivada")
        self.assertNotIn("otra", self.falso.llamadas)
        self.assertEqual(self.almacen.incidentes_abiertos(), {})

    def test_app_rota_sigue_vigilada_con_su_version_anterior(self):
        self.escribir_app("web", "esto no es toml [")
        self.m.recargar()
        self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual([a["nombre"] for a in e["apps"]], ["Otra", "Web"])
        self.assertIn("http://web/", self.falso.llamadas)
        self.assertTrue(any("web.toml" in a for a in e["avisos"]))

    def test_general_roto_mantiene_los_ajustes_anteriores(self):
        self.rutas.general.write_text("[general]\nintervalo = 1\n")
        self.m.recargar(forzar=True)
        self.assertEqual(self.m.config.general.intervalo, 30)
        self.assertIn("centinela.toml no aplicado", self.m.avisos()[0])

    def test_al_encender_el_servidor_se_da_tiempo_a_arrancar(self):
        encendido = [time.time() - 10]
        m = Monitor(self.rutas, self.almacen, ejecutar=self.falso, arranque=lambda: encendido[0])
        self.falso.fallan = {"http://web/"}
        for _ in range(3):
            m.ronda()
        self.assertTrue(m.en_gracia())
        e = m.instantanea()
        self.assertEqual((e["estado"], e["fallan"]), ("ok", []))
        self.assertEqual({a["nombre"]: a["estado"] for a in e["apps"]}["Web"], "arrancando")
        self.assertEqual(self.almacen.incidentes_abiertos(), {})
        # Lo que aún arranca no cuenta en el historial; lo demás, sí.
        self.assertEqual(self.almacen.disponibilidad(["web/salud", "otra/tcp", "*"], 0),
                         {"web/salud": None, "otra/tcp": 1.0, "*": 1.0})

        encendido[0] -= 3600   # pasa la gracia y sigue fallando: ahora sí es una caída
        m.ronda()
        self.assertEqual(m.instantanea()["fallan"], [])
        m.ronda()
        self.assertEqual(m.instantanea()["fallan"], ["Web/salud"])
        self.assertEqual(list(self.almacen.incidentes_abiertos()), ["web/salud"])

    def test_en_mantenimiento_no_se_abren_incidentes(self):
        self.falso.fallan = {"http://web/", "otra"}
        self.m.pausar("web", 600)
        for _ in range(3):
            self.m.ronda()
        e = self.m.instantanea()
        self.assertEqual({a["nombre"]: a["estado"] for a in e["apps"]},
                         {"Web": "mantenimiento", "Otra": "fallo"})
        self.assertEqual(list(self.almacen.incidentes_abiertos()), ["otra/tcp"])
        self.assertEqual(self.almacen.disponibilidad(["web/salud"], 0), {"web/salud": None})

        self.m.reanudar("web")          # se acaba y sigue fallando: ahora sí
        self.m.ronda()
        self.m.ronda()
        self.assertIn("Web/salud", self.m.instantanea()["fallan"])

    def test_ventana_de_mantenimiento_de_la_app_o_general(self):
        app = self.m.config.app("web")
        self.assertFalse(self.m.en_mantenimiento(app))
        self.escribir_app("web", WEB.replace("[[", 'mantenimiento = ["00:00-12:00", "12:00-24:00"]\n[[', 1))
        self.m.recargar()
        self.assertTrue(self.m.en_mantenimiento(self.m.config.app("web")))
        self.assertFalse(self.m.en_mantenimiento(self.m.config.app("otra")))
        self.rutas.general.write_text('[general]\nmantenimiento = ["00:00-12:00", "12:00-24:00"]\n')
        self.m.recargar(forzar=True)
        self.assertTrue(self.m.en_mantenimiento(self.m.config.app("otra")))

    def test_registra_el_arranque_del_servidor(self):
        Monitor(self.rutas, self.almacen, ejecutar=self.falso, arranque=lambda: 1_700_000_000.5)
        self.assertEqual(self.almacen._consulta("SELECT servidor FROM arranques"), [(1_700_000_000,)])

    def test_rondas_caducadas_dan_fallo(self):
        self.m.ronda()
        self.m.ultima_ronda -= 3600
        self.assertEqual(self.m.instantanea()["estado"], "fallo")

    def test_bucle_se_detiene(self):
        import threading
        parar = threading.Event()
        hilo = threading.Thread(target=self.m.bucle, args=(parar,))
        hilo.start()
        time.sleep(0.2)
        parar.set()
        self.m.despertar()
        hilo.join(timeout=5)
        self.assertFalse(hilo.is_alive())
        self.assertIsNotNone(self.m.ultima_ronda)


LATIDO = """
nombre = "Copias"
[[comprobacion]]
nombre = "nocturna"
tipo = "latido"
clave = "clave-de-la-copia"
cada_minutos = 60
"""


class TestLatido(ConInstancia):
    def setUp(self):
        super().setUp()
        self.escribir_app("copias", LATIDO)
        self.almacen = Almacen(self.rutas.base_de_datos)
        self.addCleanup(self.almacen.cerrar)
        self.m = Monitor(self.rutas, self.almacen)

    def detalle(self):
        self.m.ronda()
        s = self.m.seguimiento("copias/nocturna")
        return s.resultado.ok, s.resultado.detalle

    def envejecer(self, minutos):
        self.almacen._db.execute("UPDATE latidos SET ts = ts - ?", (minutos * 60,))

    def test_ciclo_completo(self):
        self.assertEqual(self.detalle(), (True, "esperando el primer latido"))
        self.assertFalse(self.m.latido("otra-clave-distinta", True))
        self.assertTrue(self.m.latido("clave-de-la-copia", True))
        self.assertEqual(self.detalle(), (True, "último latido hace 0 min"))
        self.envejecer(65)              # dentro del margen de 10 min
        self.assertTrue(self.detalle()[0])
        self.envejecer(10)
        self.assertEqual(self.detalle(), (False, "sin latido desde hace 1 h"))
        self.m.latido("clave-de-la-copia", False, "disco lleno")
        self.assertEqual(self.detalle(), (False, "la tarea avisó de un error"))
        self.assertEqual(self.m.seguimiento("copias/nocturna").resultado.datos["Mensaje"], "disco lleno")
        self.m.latido("clave-de-la-copia", True)
        self.assertTrue(self.detalle()[0])

    def test_si_no_avisa_nunca_tambien_salta(self):
        self.assertTrue(self.detalle()[0])
        self.almacen._db.execute("UPDATE esperas SET desde = desde - ?", (69 * 60,))
        self.assertEqual(self.detalle(), (True, "esperando el primer latido"))
        self.almacen._db.execute("UPDATE esperas SET desde = desde - ?", (2 * 60,))
        self.assertEqual(self.detalle(), (False, "sin latido: no ha avisado nunca"))
        # Un reinicio no le da otro plazo; quitarla y volver a ponerla, sí.
        self.m = Monitor(self.rutas, self.almacen)
        self.assertFalse(self.detalle()[0])
        self.escribir_app("copias", 'nombre = "Copias"\n')
        self.m.recargar()
        self.m.ronda()
        self.escribir_app("copias", LATIDO)
        self.m.recargar(forzar=True)
        self.assertTrue(self.detalle()[0])

    def test_una_tarea_muerta_hace_anos_no_vuelve_a_verde(self):
        self.m.latido("clave-de-la-copia", True)
        self.envejecer(500 * 24 * 60)
        self.assertFalse(self.detalle()[0])
        self.almacen.purgar(int(time.time()))
        self.assertEqual(self.detalle(), (False, "sin latido desde hace 500 días"))

    def test_la_clave_no_se_guarda_en_la_base_de_datos(self):
        self.m.latido("clave-de-la-copia", True)
        self.m.ronda()
        for tabla in ("latidos", "esperas"):
            filas = str(self.almacen._consulta(f"SELECT * FROM {tabla}"))
            self.assertNotEqual(filas, "[]")
            self.assertNotIn("clave-de-la-copia", filas)


if __name__ == "__main__":
    unittest.main()
