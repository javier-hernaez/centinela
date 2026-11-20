import tomllib
import unittest
from pathlib import Path

from centinela.config import ErrorConfig, cargar, interpretar

RAIZ = Path(__file__).resolve().parent.parent


def toml(texto: str) -> dict:
    return tomllib.loads(texto)


BASE = """
[[app]]
nombre = "Web"
  [[app.comprobacion]]
  tipo = "http"
  url = "http://127.0.0.1:1/"
"""


class TestConfig(unittest.TestCase):
    def test_valores_por_defecto(self):
        c = interpretar(toml(BASE))
        self.assertEqual((c.host, c.puerto), ("127.0.0.1", 8020))
        self.assertEqual(c.fallos_para_alerta, 2)
        [comp] = c.comprobaciones_activas()
        self.assertEqual(comp.clave, "Web/http")

    def test_el_ejemplo_es_valido(self):
        cargar(RAIZ / "centinela.example.toml")

    def test_app_desactivada_no_genera_comprobaciones(self):
        c = interpretar(toml(BASE.replace('nombre = "Web"', 'nombre = "Web"\nactiva = false')))
        self.assertEqual(c.comprobaciones_activas(), [])
        self.assertFalse(c.apps[0].activa)

    def test_comprobacion_desactivada(self):
        c = interpretar(toml(BASE + """
  [[app.comprobacion]]
  nombre = "puerto"
  tipo = "tcp"
  host = "127.0.0.1"
  puerto = 1
  activa = false
"""))
        self.assertEqual([x.nombre for x in c.comprobaciones_activas()], ["http"])
        self.assertEqual(c.apps[0].desactivadas, ("puerto",))

    def test_nombres_automaticos_no_chocan(self):
        c = interpretar(toml(BASE + """
  [[app.comprobacion]]
  tipo = "http"
  url = "http://127.0.0.1:2/"
"""))
        self.assertEqual([x.nombre for x in c.comprobaciones_activas()], ["http", "http-2"])

    def test_errores(self):
        casos = {
            "errata en activa": BASE.replace('nombre = "Web"', 'nombre = "Web"\nactivo = false'),
            "tipo desconocido": BASE.replace('tipo = "http"', 'tipo = "ping"'),
            "falta url": BASE.replace('url = "http://127.0.0.1:1/"', ""),
            "activa no booleana": BASE.replace('nombre = "Web"', 'nombre = "Web"\nactiva = "no"'),
            "app repetida": BASE + BASE,
            "docker sin destino": BASE.replace(
                'tipo = "http"\n  url = "http://127.0.0.1:1/"', 'tipo = "docker"'),
            "docker con los dos": BASE.replace(
                'tipo = "http"\n  url = "http://127.0.0.1:1/"',
                'tipo = "docker"\n  contenedor = "a"\n  proyecto = "b"'),
            "escuchar sin puerto": '[general]\nescuchar = "127.0.0.1"\n' + BASE,
            "tiempo mayor que intervalo": "[general]\nintervalo = 10\ntiempo_maximo = 10\n" + BASE,
            "app sin comprobaciones": '[[app]]\nnombre = "Vacía"\n',
        }
        for nombre, texto in casos.items():
            with self.subTest(nombre), self.assertRaises(ErrorConfig):
                interpretar(toml(texto))


if __name__ == "__main__":
    unittest.main()
