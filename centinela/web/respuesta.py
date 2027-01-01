"""Lo que se contesta. Es una excepción: corta el tratamiento de la petición desde donde sea."""

from __future__ import annotations


class Respuesta(Exception):
    """Corta el tratamiento de una petición con una respuesta concreta."""

    def __init__(self, codigo: int, cuerpo: str = "", cabeceras: dict | None = None,
                 tipo: str = "text/html; charset=utf-8"):
        self.codigo, self.cuerpo, self.cabeceras, self.tipo = codigo, cuerpo, cabeceras or {}, tipo


def redirigir(destino: str, cabeceras: dict | None = None) -> Respuesta:
    return Respuesta(303, "", {"Location": destino, **(cabeceras or {})})
