import tomllib
import unittest
from pathlib import Path

from centinela.config import (
    ErrorConfig, app_a_toml, cargar, guardar_app, interpretar_app, interpretar_general, nuevo_id)

from .utilidades import ConInstancia

RAIZ = Path(__file__).resolve().parent.parent

WEB = """
nombre = "Web"
[[comprobacion]]
tipo = "http"
url = "http://127.0.0.1:1/"
"""


class TestGeneral(unittest.TestCase):
    def test_valores_por_defecto(self):
        g = interpretar_general({})
        self.assertEqual((g.host, g.puerto, g.fallos_para_alerta, g.panel_publico),
                         ("127.0.0.1", 8020, 2, False))

    def test_errores(self):
        casos = {
            "clave desconocida": {"general": {"puerto": 1}},
            "escuchar sin puerto": {"general": {"escuchar": "127.0.0.1"}},
            "tiempo mayor que intervalo": {"general": {"intervalo": 10, "tiempo_maximo": 10}},
            "intervalo demasiado corto": {"general": {"intervalo": 1}},
            "grupos no lista": {"general": {"grupos": "Webs"}},
            "dominios no lista": {"general": {"dominios": "centinela.ejemplo.com"}},
            "carpetas que no son textos": {"general": {"carpetas_ficheros": [1]}},
            "Timón sin https": {"general": {"timon": "timon.ejemplo.com"}},
            "Timón con una página": {"general": {"timon": "https://timon.ejemplo.com/abrir"}},
        }
        for nombre, datos in casos.items():
            with self.subTest(nombre), self.assertRaises(ErrorConfig):
                interpretar_general(datos)

    def test_desde_fuera(self):
        g = interpretar_general({"general": {"dominios": ["Centinela.Ejemplo.com"], "clave_desde_fuera": False,
                                             "timon": "https://timon.ejemplo.com/", "carpetas_ficheros": ["~/copias"]}})
        self.assertEqual((g.dominios, g.clave_desde_fuera, g.timon, g.carpetas_ficheros),
                         (("centinela.ejemplo.com",), False, "https://timon.ejemplo.com", (Path.home() / "copias",)))

    def test_el_fichero_inicial_es_valido(self):
        from centinela.config import GENERAL_INICIAL
        interpretar_general(tomllib.loads(GENERAL_INICIAL))


class TestApp(unittest.TestCase):
    def app(self, texto: str, app_id: str = "web"):
        return interpretar_app(app_id, tomllib.loads(texto))

    def test_basica(self):
        a = self.app(WEB)
        self.assertEqual((a.nombre, a.grupo, a.activa), ("Web", "Aplicaciones", True))
        [c] = a.vigiladas
        self.assertEqual((c.clave, c.etiqueta), ("web/http", "Web/http"))

    def test_desactivar_app_o_comprobacion(self):
        self.assertEqual(self.app(WEB.replace('"Web"', '"Web"\nactiva = false')).vigiladas, [])
        a = self.app(WEB + '\n[[comprobacion]]\ntipo = "tcp"\nhost = "x"\npuerto = 1\nactiva = false\n')
        self.assertEqual([c.nombre for c in a.vigiladas], ["http"])
        self.assertEqual(len(a.comprobaciones), 2)

    def test_nombres_automaticos_no_chocan(self):
        a = self.app(WEB + '\n[[comprobacion]]\ntipo = "http"\nurl = "http://x/"\n')
        self.assertEqual([c.nombre for c in a.comprobaciones], ["http", "http-2"])

    def test_app_sin_comprobaciones_es_valida(self):
        self.assertEqual(self.app('nombre = "Vacía"').comprobaciones, ())

    def test_errores(self):
        casos = {
            "errata en activa": WEB.replace('"Web"', '"Web"\nactivo = false'),
            "sin nombre": WEB.replace('nombre = "Web"', ""),
            "tipo desconocido": WEB.replace('"http"', '"ping"'),
            "falta url": WEB.replace('url = "http://127.0.0.1:1/"', ""),
            "url sin esquema": WEB.replace("http://127.0.0.1:1/", "ftp://x"),
            "opción desconocida": WEB + 'metodo = "POST"\n',
            "activa no booleana": WEB.replace('"Web"', '"Web"\nactiva = "no"'),
            "docker sin destino": 'nombre = "D"\n[[comprobacion]]\ntipo = "docker"\n',
            "docker con los dos": ('nombre = "D"\n[[comprobacion]]\ntipo = "docker"\n'
                                   'contenedor = "a"\nproyecto = "b"\n'),
            "puerto fuera de rango": ('nombre = "T"\n[[comprobacion]]\ntipo = "tcp"\n'
                                      'host = "x"\npuerto = 70000\n'),
            "puerto como texto": 'nombre = "T"\n[[comprobacion]]\ntipo = "tcp"\nhost = "x"\npuerto = "1"\n',
            "nombre repetido": WEB + '\n[[comprobacion]]\ntipo = "http"\nnombre = "http"\nurl = "http://x/"\n',
            "barra en el nombre": WEB.replace('tipo = "http"', 'tipo = "http"\nnombre = "a/b"'),
        }
        for nombre, texto in casos.items():
            with self.subTest(nombre), self.assertRaises(ErrorConfig):
                self.app(texto)


class TestCarpeta(ConInstancia):
    def test_una_app_rota_no_impide_cargar_las_demas(self):
        self.escribir_app("buena", WEB)
        self.escribir_app("rota", "esto no es toml [")
        self.escribir_app("Mal_Nombre", WEB)
        config = cargar(self.rutas)
        self.assertEqual([a.id for a in config.apps], ["buena"])
        self.assertEqual(set(config.errores), {"rota.toml", "Mal_Nombre.toml"})

    def test_grupos_en_el_orden_configurado(self):
        self.escribir_app("a", 'nombre = "A"\ngrupo = "Infraestructura"')
        self.escribir_app("b", 'nombre = "B"\ngrupo = "Webs"')
        self.escribir_app("c", 'nombre = "C"\ngrupo = "Otros"')
        self.escribir_app("d", 'nombre = "D"')
        orden = [g for g, _ in cargar(self.rutas).por_grupo()]
        self.assertEqual(orden, ["Aplicaciones", "Webs", "Infraestructura", "Otros"])

    def test_guardar_valida_antes_de_escribir(self):
        with self.assertRaises(ErrorConfig):
            guardar_app(self.rutas, "x", {"nombre": "X", "comprobacion": [{"tipo": "nada"}]})
        self.assertFalse((self.rutas.apps / "x.toml").exists())
        with self.assertRaises(ErrorConfig):
            guardar_app(self.rutas, "../fuera", {"nombre": "X"})

    def test_los_ejemplos_del_repositorio_son_validos(self):
        ejemplos = sorted((RAIZ / "ejemplos").glob("*.toml"))
        self.assertTrue(ejemplos)
        for ruta in ejemplos:
            with self.subTest(ruta.name):
                interpretar_app(ruta.stem, tomllib.loads(ruta.read_text()))


class TestEscritura(unittest.TestCase):
    def test_ida_y_vuelta(self):
        datos = {
            "nombre": 'Raro "con comillas" \\ y\nsalto', "grupo": "Webs", "descripcion": "",
            "activa": False,
            "comprobacion": [
                {"nombre": "web", "tipo": "http", "url": "https://x/ñ", "estado_esperado": [200, 401],
                 "verificar_tls": False},
                {"nombre": "contenedores", "tipo": "docker", "proyecto": "p", "ignorar": ["a", "b"]},
            ],
        }
        leido = tomllib.loads(app_a_toml(datos))
        del datos["descripcion"]  # los textos vacíos no se escriben
        self.assertEqual(leido, datos)

    def test_nuevo_id(self):
        self.assertEqual(nuevo_id("Mi Página Web", set()), "mi-pagina-web")
        self.assertEqual(nuevo_id("ejemplo.com", set()), "ejemplo-com")
        self.assertEqual(nuevo_id("Web", {"web", "web-2"}), "web-3")
        self.assertEqual(nuevo_id("¡¡!!", set()), "app")


if __name__ == "__main__":
    unittest.main()
