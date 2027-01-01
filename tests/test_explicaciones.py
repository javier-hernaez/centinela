import unittest

from centinela.config import General, interpretar_app
from centinela.explicaciones import es_local, explicar, que_se_comprueba
from centinela.monitor import Monitor
from centinela.sistema import Medida, Sistema
from centinela.tipos import Resultado
from centinela.web.diagnostico import diagnosticar

from .utilidades import ConInstancia


def comprobacion(tipo: str, **opciones):
    app = interpretar_app("x", {"nombre": "X", "comprobacion": [{"tipo": tipo, **opciones}]})
    return app.comprobaciones[0]


class TestExplicaciones(unittest.TestCase):
    def test_que_se_comprueba(self):
        g = General()
        interna = que_se_comprueba(comprobacion("http", url="http://127.0.0.1:8000/salud"), g)
        publica = que_se_comprueba(comprobacion("http", url="https://ejemplo.com/"), g)
        self.assertIn("cada 30 s", interna)
        self.assertIn("Dirección interna", interna)
        self.assertIn("Dirección pública", publica)
        self.assertIn("healthcheck", que_se_comprueba(comprobacion("docker", proyecto="p"), g))

    def test_es_local(self):
        self.assertTrue(es_local("http://localhost:3000/"))
        self.assertTrue(es_local("127.0.0.1"))
        self.assertFalse(es_local("https://ejemplo.com/"))

    def test_fallos_http(self):
        c = comprobacion("http", url="https://ejemplo.com/")
        self.assertIn("app que hay detrás", explicar(c, "HTTP 502").significa)
        self.assertIn("túnel", explicar(c, "HTTP 530").significa)
        self.assertIn("Nada está escuchando", explicar(c, "conexión rechazada").significa)
        self.assertIn("no contiene el texto", explicar(c, "HTTP 200, falta el texto esperado").significa)
        self.assertIn("Códigos esperados", explicar(c, "HTTP 401").hacer[0])
        self.assertIn("«raro»", explicar(c, "raro").significa)
        a_ratos = explicar(c, "falla a ratos: HTTP 502").significa
        self.assertTrue(a_ratos.startswith("Unas veces responde bien"))
        self.assertIn("app que hay detrás", a_ratos)

    def test_latido_que_no_llega(self):
        c = comprobacion("latido", clave="una-clave-de-prueba", cada_minutos=60)
        self.assertIn("al menos una vez", explicar(c, "sin latido: no ha avisado nunca").significa)
        self.assertIn("demasiado tiempo", explicar(c, "sin latido desde hace 3 h").significa)

    def test_fecha_antigua(self):
        c = comprobacion("http", url="http://127.0.0.1:8080/estado", campo_fecha="version", max_dias=30)
        self.assertIn("«version» no tiene más de 30 días", que_se_comprueba(c, General()))
        self.assertIn("actualizarse solo", explicar(c, "«version» de hace 38 días (máximo 30)").significa)
        self.assertIn("no está el dato", explicar(c, "HTTP 200, sin fecha en «version»").significa)

    def test_fallos_docker(self):
        c = comprobacion("docker", proyecto="mi app")
        x = explicar(c, "worker: exited (código 137)")
        self.assertTrue(x.significa.startswith("El servicio «worker» está parado"))
        self.assertIn("memoria", x.significa)
        varios = explicar(c, "web: reiniciándose en bucle; db: en marcha pero unhealthy").significa
        self.assertIn("«web», «db»", varios)
        self.assertIn("«db» no tiene contenedor", explicar(c, "db: no existe").significa)
        self.assertIn("Docker no contesta", explicar(c, "sin respuesta en 5 s").significa)
        # Los nombres van entre comillas en las órdenes.
        self.assertEqual(x.ordenes[0], "docker compose -p 'mi app' ps -a")

    def test_fichero(self):
        c = comprobacion("fichero", ruta="~/copias/estado.json", horas_maximas=36,
                         contiene="ok")
        self.assertIn("más de 36 h", que_se_comprueba(c, General()))
        self.assertIn("no se ha ejecutado", explicar(c, "sin actualizar desde hace 2 días").significa)
        self.assertIn("error", explicar(c, "falta el texto esperado").significa)
        self.assertIn("aún no ha llegado", explicar(c, "con fecha del futuro").significa)
        self.assertEqual(explicar(c, "no encontrado").ordenes,
                         ["ls -l --time-style=long-iso ~/copias/estado.json",
                          "head -c 2000 ~/copias/estado.json"])

    def test_fallos_systemd(self):
        c = comprobacion("systemd", unidad="x.service", usuario=True)
        x = explicar(c, "unidad failed")
        self.assertIn("parado por un error", x.significa)
        self.assertEqual(x.ordenes, ["systemctl --user status x.service",
                                     "journalctl --user-unit x.service -n 50"])


APPS = {
    "uno": """nombre = "Uno"
[[comprobacion]]
nombre = "web"
tipo = "http"
url = "http://127.0.0.1:1/"
[[comprobacion]]
nombre = "contenedores"
tipo = "docker"
proyecto = "uno"
[[comprobacion]]
nombre = "publica"
tipo = "http"
url = "https://uno.ejemplo.com/"
""",
    "dos": """nombre = "Dos"
[[comprobacion]]
nombre = "contenedores"
tipo = "docker"
proyecto = "dos"
[[comprobacion]]
nombre = "publica"
tipo = "http"
url = "https://dos.ejemplo.com/"
""",
}


class TestDiagnostico(ConInstancia):
    def setUp(self):
        super().setUp()
        for app_id, texto in APPS.items():
            self.escribir_app(app_id, texto)
        from centinela.almacen import Almacen
        self.almacen = Almacen(":memory:")
        self.addCleanup(self.almacen.cerrar)
        self.fallos: dict[str, str] = {}
        self.m = Monitor(self.rutas, self.almacen, ejecutar=self.ejecutar)
        self.sistema = Sistema(None, ())

    def ejecutar(self, tipo, opciones, ctx):
        objetivo = opciones.get("url") or opciones.get("proyecto")
        if objetivo in self.fallos:
            return Resultado(False, self.fallos[objetivo])
        return Resultado(True, "bien")

    def titulos(self, sistema=None):
        self.m.ronda()
        self.m.ronda()
        return [p.titulo for p in diagnosticar(self.m, sistema or self.sistema)]

    def test_todo_bien_sin_pistas(self):
        self.assertEqual(self.titulos(), [])

    def test_docker_no_responde(self):
        self.fallos = {"uno": "sin respuesta en 5 s", "dos": "sin respuesta en 5 s"}
        self.assertEqual(self.titulos(), ["Docker no responde"])

    def test_fallan_todas_las_publicas(self):
        self.fallos = {"https://uno.ejemplo.com/": "HTTP 530", "https://dos.ejemplo.com/": "HTTP 530"}
        self.assertEqual(self.titulos(),
                         ["Las apps funcionan, pero no se llega a ellas desde internet"])

    def test_una_app_falla_solo_por_fuera(self):
        self.fallos = {"https://uno.ejemplo.com/": "HTTP 502"}
        self.assertEqual(self.titulos(), ["Uno: funciona por dentro, pero no desde internet"])

    def test_falla_todo(self):
        self.fallos = {o: "conexión rechazada" for o in (
            "http://127.0.0.1:1/", "uno", "dos", "https://uno.ejemplo.com/", "https://dos.ejemplo.com/")}
        self.assertEqual(self.titulos(), ["Falla todo a la vez"])

    def test_avisos_del_servidor(self):
        disco = Medida("Disco", "95 GB de 100 GB (95 %)", 0.95, "grave", "Lleno")
        self.assertEqual(self.titulos(Sistema(None, (disco,))),
                         ["Disco del servidor: 95 GB de 100 GB (95 %)"])


if __name__ == "__main__":
    unittest.main()
