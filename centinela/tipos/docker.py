"""Comprobación de Docker: contenedores en marcha y sanos.

Se habla directamente con la API de Docker por su socket Unix, sin
depender del cliente `docker` ni de bibliotecas externas.
"""

from __future__ import annotations

import http.client
import json
import socket
import urllib.parse
from datetime import datetime, timezone

from . import Campo, Contexto, ErrorValidacion, Resultado, Tipo


class _ConexionUnix(http.client.HTTPConnection):
    def __init__(self, ruta: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._ruta = ruta

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self._ruta)
        except OSError:
            s.close()
            raise
        self.sock = s


NO_EXISTE = "no existe"     # el servicio debería estar y no tiene contenedor


class ErrorDocker(Exception):
    pass


def docker_get(ruta_socket: str, ruta: str, tiempo_maximo: float):
    """GET a la API de Docker. Devuelve el JSON, o None si responde 404."""
    conexion = _ConexionUnix(ruta_socket, tiempo_maximo)
    try:
        conexion.request("GET", ruta)
        r = conexion.getresponse()
        cuerpo = r.read()
    finally:
        conexion.close()
    if r.status == 404:
        return None
    if r.status != 200:
        raise ErrorDocker(f"la API de Docker respondió {r.status}")
    return json.loads(cuerpo)


def listar(ruta_socket: str, tiempo_maximo: float, proyecto: str | None = None,
           todos: bool = True) -> list[dict]:
    ruta = "/containers/json?all=" + ("true" if todos else "false")
    if proyecto is not None:
        filtro = json.dumps({"label": [f"com.docker.compose.project={proyecto}"]})
        ruta += "&filters=" + urllib.parse.quote(filtro)
    return docker_get(ruta_socket, ruta, tiempo_maximo) or []


def evaluar_contenedor(info: dict) -> tuple[bool, str]:
    """Decide si un contenedor está bien a partir de su `docker inspect`."""
    estado = info.get("State", {})
    if estado.get("Restarting"):
        return False, "reiniciándose en bucle"
    if estado.get("Status") != "running":
        codigo = estado.get("ExitCode")
        extra = f" (código {codigo})" if estado.get("Status") == "exited" else ""
        return False, f"{estado.get('Status', 'desconocido')}{extra}"
    salud = (estado.get("Health") or {}).get("Status")
    if salud is None:
        return True, "en marcha"
    if salud == "healthy":
        return True, "en marcha (healthy)"
    if salud == "starting":
        return False, "arrancando"
    return False, f"en marcha pero {salud}"


def resumen_contenedor(info: dict) -> str:
    """Una línea con lo que interesa al administrar: salud, antigüedad, reinicios, imagen."""
    ok, estado = evaluar_contenedor(info)
    partes = [estado]
    inicio = _fecha_docker(info.get("State", {}).get("StartedAt", ""))
    if inicio and info.get("State", {}).get("Status") == "running":
        partes.append(f"arrancado hace {_duracion(datetime.now(timezone.utc) - inicio)}")
    reinicios = info.get("RestartCount")
    if reinicios:
        partes.append(f"{reinicios} reinicios")
    imagen = (info.get("Config") or {}).get("Image")
    if imagen:
        partes.append(imagen)
    return " · ".join(partes)


def _fecha_docker(texto: str) -> datetime | None:
    if not texto or texto.startswith("0001-"):
        return None
    try:
        # Docker da nanosegundos; datetime solo admite microsegundos.
        base, _, resto = texto.partition(".")
        return datetime.fromisoformat(base).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _duracion(delta) -> str:
    s = int(delta.total_seconds())
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h"
    dias = s // 86400
    return "1 día" if dias == 1 else f"{dias} días"


def _validar(o: dict) -> None:
    if bool(o.get("contenedor")) == bool(o.get("proyecto")):
        raise ErrorValidacion("indica «contenedor» o «proyecto» (uno de los dos)")
    if o.get("servicios") and not o.get("proyecto"):
        raise ErrorValidacion("«servicios» solo sirve con «proyecto»")
    if repetidos := set(o.get("servicios", [])) & set(o.get("ignorar", [])):
        raise ErrorValidacion(f"«{min(repetidos)}» no puede ser a la vez imprescindible e ignorado")


def _dependencias(etiquetas: dict[str, str]) -> set[str]:
    """Servicios que tienen que estar para que este funcione («db:service_healthy:false,…»).

    Los que solo tienen que terminar (una migración) no cuentan: su contenedor puede no estar.
    """
    partes = [d.split(":") for d in etiquetas.get("com.docker.compose.depends_on", "").split(",") if d]
    return {p[0] for p in partes if p[1:2] != ["service_completed_successfully"]}


def _comprobar(o: dict, ctx: Contexto) -> Resultado:
    if o.get("contenedor"):
        nombre = urllib.parse.quote(o["contenedor"], safe="")
        info = docker_get(ctx.socket_docker, f"/containers/{nombre}/json", ctx.tiempo_maximo)
        if info is None:
            return Resultado(False, "el contenedor no existe")
        ok, detalle = evaluar_contenedor(info)
        return Resultado(ok, detalle, datos={"Contenedor": resumen_contenedor(info)})

    ignorar = set(o.get("ignorar", []))
    esperados = set(o.get("servicios", []))
    servicios = []
    for resumen in listar(ctx.socket_docker, ctx.tiempo_maximo, o["proyecto"]):
        etiquetas = resumen.get("Labels") or {}
        servicio = etiquetas.get("com.docker.compose.service", resumen["Id"][:12])
        # Los `docker compose run` sueltos no forman parte del despliegue.
        if etiquetas.get("com.docker.compose.oneoff") == "True" or servicio in ignorar:
            continue
        esperados |= _dependencias(etiquetas)
        info = docker_get(ctx.socket_docker, f"/containers/{resumen['Id']}/json",
                          ctx.tiempo_maximo)
        if info is None:  # desapareció entre las dos llamadas
            continue
        servicios.append((servicio, *evaluar_contenedor(info), resumen_contenedor(info)))

    if not servicios:
        return Resultado(False, "no hay contenedores del proyecto")
    # Un contenedor borrado no sale en la lista: hay que echarlo en falta.
    faltan = esperados - ignorar - {s for s, *_ in servicios}
    servicios += [(s, False, NO_EXISTE, NO_EXISTE) for s in faltan]
    servicios.sort()
    datos = {s: linea for s, _, _, linea in servicios}
    malos = [f"{s}: {d}" for s, ok, d, _ in servicios if not ok]
    if malos:
        return Resultado(False, "; ".join(malos), datos=datos)
    n = len(servicios)
    return Resultado(True, "1 contenedor en marcha" if n == 1
                     else f"{n} contenedores en marcha", datos=datos)


TIPO = Tipo(
    nombre="docker",
    titulo="Contenedores de Docker",
    descripcion=("Un contenedor, o todos los de un proyecto de Docker Compose, en marcha y, "
                 "si tienen healthcheck, sanos."),
    campos=(
        Campo("proyecto", "Proyecto de Compose",
              ayuda="Vigila todos sus contenedores, también los que se añadan después"),
        Campo("contenedor", "o bien un contenedor concreto", ayuda="Nombre del contenedor"),
        Campo("servicios", "Servicios que no pueden faltar", "lista_texto",
              ayuda="Separados por comas. Falla si a alguno le han borrado el contenedor. "
                    "Los que otro necesita (depends_on) ya se echan en falta solos"),
        Campo("ignorar", "Servicios que pueden estar parados", "lista_texto",
              ayuda="Separados por comas. Solo con proyecto"),
    ),
    comprobar=_comprobar,
    validar=_validar,
    objetivo=lambda o: (f"proyecto {o['proyecto']}" if o.get("proyecto")
                        else f"contenedor {o['contenedor']}"),
)
