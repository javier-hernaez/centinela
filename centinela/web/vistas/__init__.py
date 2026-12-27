"""Páginas HTML del panel.

Sin entrar con la clave (si el panel es público) se ven el estado, las
estadísticas y los incidentes, pero no qué se vigila exactamente ni los datos
técnicos de cada comprobación.
"""

from .app import PAUSAS, detalle_app
from .base import PERIODOS, Vista, error, q, url_app, url_comprobacion
from .formularios import (adentro, confirmar_borrado, descubrir, elegir_tipo, entrar, form_app,
                          form_comprobacion, form_pagina)
from .maquina import servidor
from .panel import incidentes, panel

__all__ = ["PAUSAS", "PERIODOS", "Vista", "adentro", "confirmar_borrado", "descubrir", "detalle_app",
           "elegir_tipo", "entrar", "error", "form_app", "form_comprobacion", "form_pagina", "incidentes",
           "panel", "q", "servidor", "url_app", "url_comprobacion"]
