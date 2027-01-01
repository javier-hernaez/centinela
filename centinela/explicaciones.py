"""Explicaciones en lenguaje llano: qué se comprueba, qué significa un fallo y qué hacer.

`explicar` traduce el detalle corto de un resultado («HTTP 502», «exited
(código 137)»…) a una frase que entiende cualquiera, con consejos y, para
quien administra, las órdenes con las que mirar qué pasa en el servidor.
"""

from __future__ import annotations

import re
import shlex
import urllib.parse
from dataclasses import dataclass, field

from .config import Comprobacion, General
from .tipos import A_RATOS, ventana_a_ratos

# Errores que apuntan a Docker y no a un contenedor.
ERRORES_DOCKER = ("sin respuesta", "conexión rechazada", "conexión cortada", "no encontrado",
                  "permiso denegado", "la API de Docker")


@dataclass(frozen=True)
class Explicacion:
    significa: str
    hacer: list[str] = field(default_factory=list)
    # Órdenes para investigar en el servidor (solo para quien administra).
    ordenes: list[str] = field(default_factory=list)


def es_local(url_o_host: str) -> bool:
    """La dirección apunta al propio servidor (no sale a internet)."""
    host = urllib.parse.urlsplit(url_o_host).hostname if "://" in url_o_host else url_o_host
    host = (host or "").lower()
    return host in ("localhost", "::1", "0.0.0.0") or host.startswith("127.")


def es_publica(c: Comprobacion) -> bool:
    return c.tipo == "http" and not es_local(c.opciones.get("url", ""))


# --- qué se comprueba ----------------------------------------------------------

def que_se_comprueba(c: Comprobacion, g: General) -> str:
    o = c.opciones
    cada = f"cada {g.intervalo:g} s"
    if c.tipo == "http":
        codigos = o.get("estado_esperado")
        esperado = (f"con el código {', '.join(map(str, codigos))}" if codigos
                    else "con un código 2xx o 3xx")
        texto = f"Se abre {cada}; bien si contesta {esperado} en menos de {g.tiempo_maximo:g} s"
        if o.get("contiene"):
            texto += " y contiene el texto esperado"
        if o.get("campo_fecha"):
            texto += f", y si «{o['campo_fecha']}» no tiene más de {o.get('max_dias')} días"
        if o.get("campo_json"):
            texto += f", con «{o['campo_json']}» = «{o['valor_json']}»"
        if o.get("latencia_maxima"):
            texto += f", en {o['latencia_maxima']} ms como mucho"
        if o.get("dias_certificado"):
            texto += f", y si al certificado le quedan al menos {o['dias_certificado']} días"
        texto += ". "
        if es_local(o.get("url", "")):
            texto += "Dirección interna: prueba la app sin pasar por internet."
        else:
            texto += "Dirección pública: prueba también el dominio, el certificado y el proxy."
        return texto
    if c.tipo == "docker":
        if o.get("proyecto"):
            return f"Todos los contenedores del proyecto en marcha y sanos (healthcheck), {cada}."
        return f"Contenedor en marcha y sano (healthcheck), {cada}."
    if c.tipo == "tcp":
        return f"El puerto acepta conexiones, {cada}. No comprueba qué responde."
    if c.tipo == "systemd":
        return f"El servicio está activo en systemd, {cada}."
    if c.tipo == "fichero":
        horas = o.get("horas_maximas", 26)
        texto = f"Si pasan más de {horas} h sin cambios, la tarea que lo escribe ha fallado."
        if o.get("contiene"):
            texto += " Tiene que contener un texto concreto."
        return texto
    if c.tipo == "latido":
        return (f"La tarea avisa al terminar. Falla si pasa más de {_minutos(o['cada_minutos'])} sin avisar "
                f"(con {_minutos(o.get('margen_minutos', 10))} de margen), o si ella misma avisa de un error.")
    return ""


def _minutos(n: int) -> str:
    for minutos, nombre in ((1440, "día" if n == 1440 else "días"), (60, "h")):
        if n and n % minutos == 0:
            return f"{n // minutos} {nombre}"
    return f"{n} min"


def como_avisar(c: Comprobacion, g: General) -> list[str]:
    """Órdenes para poner al final de una tarea vigilada por latido (llevan su clave)."""
    if c.tipo != "latido":
        return []
    host = "127.0.0.1" if g.host in ("0.0.0.0", "::") else g.host
    url = f"http://{f'[{host}]' if ':' in host else host}:{g.puerto}/latido/{c.opciones['clave']}"
    return [f"mi-tarea && curl -fsS -m 10 --retry 5 -o /dev/null {url} \\\n  || curl -fsS -m 10 -o /dev/null {url}/fallo"]


def cuando_se_da_por_caida(g: General) -> str:
    n = g.fallos_para_alerta
    if n == 1:
        return "Se da por caída en cuanto falla una vez."
    cuantos, demasiados = ventana_a_ratos(n)
    return (f"Se da por caída tras {n} fallos seguidos (unos {n * g.intervalo:g} s), "
            f"o si falla a ratos: {demasiados} de las últimas {cuantos} veces.")


# --- qué significa un fallo ----------------------------------------------------

def explicar(c: Comprobacion, detalle: str) -> Explicacion:
    base = {"http": _http, "tcp": _tcp, "docker": _docker, "systemd": _systemd,
            "fichero": _fichero, "latido": _latido}.get(c.tipo)
    a_ratos, detalle = detalle.startswith(A_RATOS), detalle.removeprefix(A_RATOS)
    e = base(detalle) if base else None
    if e is None:
        e = Explicacion(f"La comprobación ha fallado con este mensaje: «{detalle}».")
    significa = e.significa
    if a_ratos:
        significa = f"Unas veces responde bien y otras no. Cuando falla: {significa}"
    return Explicacion(significa, e.hacer, _ordenes(c))


def _conexion(detalle: str) -> Explicacion | None:
    """Errores de red comunes a HTTP y TCP."""
    if detalle.startswith("conexión rechazada"):
        return Explicacion(
            "Nada está escuchando en esa dirección y puerto: la app está parada, se ha caído "
            "o todavía está arrancando.",
            ["Comprueba que la app (o su contenedor) esté en marcha.",
             "Si acaba de reiniciarse, espera un minuto: puede estar arrancando."])
    if detalle.startswith("sin respuesta"):
        return Explicacion(
            "No ha contestado a tiempo: la app está colgada, saturada, o la red va muy lenta.",
            ["Mira si el servidor va justo de CPU o de memoria (widget «Servidor»).",
             "Revisa los registros de la app: puede estar bloqueada esperando a otra cosa."])
    if detalle.startswith("conexión cortada"):
        return Explicacion(
            "La conexión se cortó a mitad: la app se reinició o se cerró mientras respondía.",
            ["Si se repite, revisa los registros de la app por si se está reiniciando."])
    if detalle.startswith("no se resuelve el nombre"):
        return Explicacion(
            "No se ha podido traducir el dominio a una dirección (DNS): el servidor no tiene "
            "internet, el DNS falla o el dominio ya no apunta a ningún sitio.",
            ["Comprueba que el servidor tenga conexión a internet.",
             "Revisa que el dominio no haya caducado y que sus registros DNS sigan ahí."])
    if detalle.startswith("permiso denegado"):
        return Explicacion("El sistema no deja a Centinela conectarse a esa dirección.")
    return None


def _http(detalle: str) -> Explicacion | None:
    e = _conexion(detalle)
    if e:
        return e
    if detalle.startswith("certificado TLS no válido"):
        return Explicacion(
            "El certificado HTTPS no es válido: ha caducado, no corresponde a este dominio o no "
            "lo firma una autoridad reconocida. Los navegadores enseñarán un aviso de seguridad.",
            ["Renueva el certificado o revisa la configuración HTTPS del proxy."])
    if detalle.startswith("error TLS"):
        return Explicacion(
            "Ha fallado la conexión segura (HTTPS) antes de llegar a la página.",
            ["Revisa la configuración HTTPS del proxy o del túnel."])
    if re.match(r"«.+» de hace \d+ días", detalle):
        return Explicacion(
            "La app responde, pero la fecha que da en ese dato es más antigua de lo permitido: algo "
            "que debería actualizarse solo (una dependencia, una sincronización) lleva tiempo parado.",
            ["Mira por qué no se ha actualizado: la tarea que lo hace, el CI o la imagen desplegada."])
    if detalle.startswith("el certificado caduca"):
        return Explicacion(
            "La página responde, pero su certificado HTTPS está a punto de caducar. Cuando caduque, los "
            "navegadores la bloquearán con un aviso de seguridad.",
            ["Mira por qué no se ha renovado solo (certbot, el proxy…) y renuévalo a mano si hace falta."])
    m = re.match(r"HTTP (\d{3})(.*)", detalle)
    if not m:
        return None
    codigo, resto = int(m.group(1)), m.group(2)
    if "sin fecha en «" in resto:
        return Explicacion(
            f"La página responde (código {codigo}), pero en la respuesta no está el dato con la fecha "
            "que se vigila, o no es una fecha.",
            ["Abre la dirección y comprueba el nombre del campo en «campo_fecha»."])
    if "no vale lo esperado" in resto:
        return Explicacion(
            f"La página responde (código {codigo}), pero el dato que se vigila en su respuesta no tiene el "
            "valor que debería: la propia app está diciendo que algo no va bien.",
            ["Abre la dirección y mira qué dice; el valor recibido sale en los datos de la comprobación."])
    if resto.startswith(", lenta"):
        return Explicacion(
            "La página responde bien, pero tarda más de lo admitido: la app o el servidor van cargados.",
            ["Mira la carga del servidor y la gráfica de tiempo de respuesta, por si va a más.",
             "Si siempre ha sido así de lenta, sube el máximo."])
    if "falta el texto esperado" in resto:
        return Explicacion(
            f"La página responde (código {codigo}), pero no contiene el texto que debería: puede "
            "estar enseñando una página de error o de mantenimiento.",
            ["Abre la página en el navegador y mira qué enseña."])
    textos = {
        502: ("El proxy o túnel que hay delante (Cloudflare, nginx…) funciona, pero no consigue "
              "hablar con la app que hay detrás. Casi siempre quiere decir que la app está parada.",
              ["Comprueba que la app y sus contenedores estén en marcha.",
               "Si la comprobación interna de la app funciona, revisa a dónde apunta el proxy."]),
        503: ("La app (o el proxy) dice que ahora no puede atender: está arrancando, en "
              "mantenimiento o sobrecargada.",
              ["Si dura más de unos minutos, revisa los registros de la app."]),
        504: ("El proxy esperó a la app y se cansó de esperar: la app está colgada o tarda "
              "demasiado en contestar.",
              ["Revisa la carga del servidor y los registros de la app."]),
        530: ("Error de Cloudflare: no consigue llegar al servidor. Normalmente el túnel "
              "(cloudflared) está parado o desconectado, o el servidor se ha quedado sin internet.",
              ["Comprueba el servicio del túnel y la conexión a internet del servidor."]),
        500: ("La app está en marcha, pero ha fallado al atender la petición (error interno): "
              "base de datos, configuración, un fallo en el código…",
              ["El motivo exacto está en los registros de la app."]),
        404: ("La página no existe: la dirección vigilada está mal o la app ha cambiado sus rutas.",
              ["Abre la dirección en el navegador y corrígela si ha cambiado."]),
        429: ("La app está rechazando peticiones por recibir demasiadas.",
              ["Si es por Centinela, aumenta el intervalo entre comprobaciones."]),
    }
    if codigo in textos:
        significa, hacer = textos[codigo]
        return Explicacion(significa, hacer)
    if codigo in (401, 403):
        return Explicacion(
            f"La página pide identificarse o deniega el acceso (código {codigo}).",
            ["Si es lo normal, añade este código a «Códigos esperados» al editar la comprobación."])
    if 520 <= codigo <= 527:
        return Explicacion(
            f"Error de Cloudflare ({codigo}): algo falla entre Cloudflare y el servidor "
            "(la app se corta, responde mal o hay un problema de HTTPS en el origen).",
            ["Comprueba que la app funcione desde dentro del servidor."])
    if codigo >= 500:
        return Explicacion(f"Error del servidor (código {codigo}): la app o el proxy han fallado.")
    if codigo >= 400:
        return Explicacion(
            f"La petición ha sido rechazada (código {codigo}).",
            ["Si es lo normal, añade este código a «Códigos esperados»."])
    return Explicacion(
        f"La página responde con el código {codigo}, que no está entre los esperados.",
        ["Si es lo normal, añádelo a «Códigos esperados»."])


def _tcp(detalle: str) -> Explicacion | None:
    return _conexion(detalle)


def _docker(detalle: str) -> Explicacion | None:
    if detalle.startswith(ERRORES_DOCKER):
        if detalle.startswith("permiso denegado"):
            return Explicacion(
                "Centinela no tiene permiso para hablar con Docker.",
                ["Añade el usuario que ejecuta Centinela al grupo «docker» y reinícialo."])
        if detalle.startswith("no encontrado"):
            return Explicacion(
                "No existe el socket de Docker: Docker no está instalado o no está en marcha.",
                ["Comprueba que el servicio de Docker esté activo."])
        return Explicacion(
            "Docker no contesta: el servicio de Docker está parado, arrancando o muy cargado. "
            "Si fallan a la vez todas las comprobaciones de contenedores, el problema es Docker, "
            "no las apps.",
            ["Comprueba que el servicio de Docker esté activo."])
    if detalle == "el contenedor no existe":
        return Explicacion(
            "Docker no tiene ningún contenedor con ese nombre: se ha borrado, o se ha vuelto a "
            "crear con otro nombre.",
            ["Si se renombró, actualiza el nombre en la comprobación."])
    if detalle == "no hay contenedores del proyecto":
        return Explicacion(
            "No hay ningún contenedor de ese proyecto de Compose: el proyecto está bajado "
            "(docker compose down) o se llama de otra forma.",
            ["Levántalo con «docker compose up -d» en la carpeta de la app."])
    # «servicio: problema; otro: problema» (proyecto) o «problema» (contenedor).
    partes = [p.partition(": ") for p in detalle.split("; ")]
    if all(sep for _, sep, _ in partes):
        nombres = [n for n, _, _ in partes]
        problema = partes[0][2]
        prefijo = (f"El servicio «{nombres[0]}»" if len(nombres) == 1
                   else f"Los servicios {', '.join(f'«{n}»' for n in nombres)} tienen problemas. «{nombres[0]}»")
    else:
        problema, prefijo = detalle, "El contenedor"
    e = _contenedor(problema)
    if e is None:
        return None
    return Explicacion(f"{prefijo} {e.significa}", e.hacer)


def _contenedor(problema: str) -> Explicacion | None:
    """Explicación de `tipos.docker.evaluar_contenedor`, sin sujeto («… está parado»)."""
    logs = "Mira sus registros: el error suele estar en las últimas líneas."
    if problema == "reiniciándose en bucle":
        return Explicacion(
            "arranca, falla y Docker lo vuelve a arrancar una y otra vez. Casi siempre es un "
            "error de la app al arrancar: configuración, una variable de entorno, una base de "
            "datos que no está…", [logs])
    m = re.match(r"exited \(código (-?\d+)\)", problema)
    if m:
        codigo = int(m.group(1))
        motivo = {
            0: "terminó sin error: alguien lo paró o su proceso acabó por sí solo.",
            137: ("fue matado a la fuerza (código 137): o el servidor se quedó sin memoria y el "
                  "sistema lo eliminó, o alguien lo paró de golpe."),
            143: "se paró con una orden normal de parada (código 143), por ejemplo docker stop.",
            139: "se cerró por un fallo grave del programa (código 139, violación de segmento).",
        }.get(codigo, f"se paró por un error de la app (código {codigo}).")
        hacer = [logs]
        if codigo == 137:
            hacer.insert(0, "Mira la memoria del servidor (widget «Servidor»).")
        hacer.append("Vuelve a levantarlo con «docker compose up -d».")
        return Explicacion(f"está parado: {motivo}", hacer)
    if problema == "no existe":
        return Explicacion(
            "no tiene contenedor: lo han borrado, o no se ha vuelto a crear.",
            ["Levántalo con «docker compose up -d» en la carpeta de la app.",
             "Si lo has quitado a propósito, quítalo también de la comprobación."])
    if problema == "created":
        return Explicacion("está creado pero nunca se ha llegado a arrancar.",
                           ["Arráncalo con «docker compose up -d»."])
    if problema == "paused":
        return Explicacion("está en pausa.", ["Reanúdalo con «docker unpause»."])
    if problema == "arrancando":
        return Explicacion(
            "está en marcha, pero su comprobación de salud (healthcheck) todavía no ha dado el "
            "visto bueno: está arrancando.",
            ["Si tarda más de unos minutos, mira sus registros."])
    if problema.startswith("en marcha pero"):
        return Explicacion(
            "está en marcha, pero su propia comprobación de salud (healthcheck) falla: la app "
            "está viva pero no funciona bien.", [logs])
    if problema in ("dead", "removing"):
        return Explicacion("está muerto o se está borrando.", [logs])
    return None


def _systemd(detalle: str) -> Explicacion | None:
    estados = {
        "unidad failed": ("El servicio se ha parado por un error. Si ya ha agotado los "
                          "reintentos, systemd no lo volverá a arrancar solo.",
                          ["Mira el registro del servicio para ver el error.",
                           "Arréglalo y reinícialo con systemctl restart."]),
        "unidad inactive": ("El servicio está parado: no se ha arrancado, o alguien lo paró.",
                            ["Arráncalo con systemctl start y, para que arranque solo al "
                             "encender el servidor, systemctl enable."]),
        "unidad activating": ("El servicio está arrancando, o reintentando arrancar tras un fallo.",
                              ["Si no termina de arrancar, mira su registro."]),
        "unidad deactivating": ("El servicio se está parando.", []),
        "unidad reloading": ("El servicio está recargando su configuración.", []),
        "la unidad no existe": ("systemd no conoce ese servicio: el nombre está mal, o no está "
                                "instalado.",
                                ["Revisa el nombre de la unidad en la comprobación."]),
        "systemd no está disponible en este equipo": (
            "Este equipo no usa systemd, así que no se pueden vigilar sus servicios.", []),
    }
    if detalle in estados:
        significa, hacer = estados[detalle]
        return Explicacion(significa, hacer)
    return None


def _fichero(detalle: str) -> Explicacion | None:
    if detalle.startswith("sin actualizar"):
        return Explicacion(
            "El fichero lleva más tiempo del esperado sin cambiar: la tarea que lo escribe no se "
            "ha ejecutado, o ha fallado antes de terminar.",
            ["Comprueba que la tarea programada (temporizador de systemd, cron…) siga activa.",
             "Mira su registro para ver si ha fallado."])
    if detalle == "con fecha del futuro":
        return Explicacion(
            "El fichero tiene una fecha que aún no ha llegado, así que no se puede saber si es reciente: "
            "el reloj del servidor se ha adelantado, o alguien le ha cambiado la fecha.",
            ["Comprueba la hora del servidor con «timedatectl»."])
    if detalle == "falta el texto esperado":
        return Explicacion(
            "El fichero se ha actualizado, pero no dice lo que debería: lo normal es que la "
            "tarea haya terminado con un error y lo haya dejado escrito ahí.",
            ["Mira el contenido del fichero y el registro de la tarea."])
    if detalle == "no encontrado":
        return Explicacion("El fichero no existe: la tarea no ha llegado a ejecutarse nunca, o "
                           "la ruta está mal.", ["Revisa la ruta en la comprobación."])
    if detalle == "permiso denegado":
        return Explicacion("Centinela no tiene permiso para leer el fichero.",
                           ["Revisa los permisos del fichero y de sus carpetas."])
    return None


def _latido(detalle: str) -> Explicacion | None:
    if detalle == "sin latido: no ha avisado nunca":
        return Explicacion(
            "La tarea tendría que haber avisado ya al menos una vez y no lo ha hecho.",
            ["Comprueba que la tarea lleve al final la orden que aparece aquí, con la clave correcta.",
             "Comprueba que la tarea programada esté activa y mira su registro."])
    if detalle.startswith("sin latido"):
        return Explicacion(
            "La tarea lleva demasiado tiempo sin avisar: no se ha ejecutado, se ha quedado colgada o ha "
            "terminado mal antes de llegar al aviso.",
            ["Comprueba que la tarea programada siga activa y mira su registro.",
             "Si la tarea va bien, comprueba que desde donde se ejecuta se llegue a Centinela."])
    if detalle == "la tarea avisó de un error":
        return Explicacion("La tarea se ha ejecutado, pero ha terminado con un error y ha avisado de ello.",
                           ["Mira el registro de la tarea. Se da por resuelto con el próximo aviso bueno."])
    return None


# --- órdenes para investigar -----------------------------------------------------

def _ordenes(c: Comprobacion) -> list[str]:
    o = c.opciones
    q = shlex.quote
    if c.tipo == "docker":
        if o.get("proyecto"):
            p = q(o["proyecto"])
            return [f"docker compose -p {p} ps -a", f"docker compose -p {p} logs --tail 50"]
        n = q(o["contenedor"])
        return [f"docker ps -a --filter name={n}", f"docker logs --tail 50 {n}"]
    if c.tipo == "systemd":
        u = q(o["unidad"])
        if o.get("usuario"):
            return [f"systemctl --user status {u}", f"journalctl --user-unit {u} -n 50"]
        return [f"systemctl status {u}", f"journalctl -u {u} -n 50"]
    if c.tipo == "http":
        return [f"curl -sS -o /dev/null -w '%{{http_code}} en %{{time_total}} s\\n' {q(o['url'])}"]
    if c.tipo == "tcp":
        return [f"ss -ltnp | grep ':{o['puerto']} '"]
    if c.tipo == "fichero":
        r = q(o["ruta"])
        if o["ruta"].startswith("~/"):
            r = "~/" + q(o["ruta"][2:])
        return [f"ls -l --time-style=long-iso {r}", f"head -c 2000 {r}"]
    return []
