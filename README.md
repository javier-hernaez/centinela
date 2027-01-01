# Centinela

Panel para vigilar las aplicaciones y servicios de un servidor propio: páginas
web, contenedores de Docker, puertos, servicios de systemd y tareas programadas
como las copias de seguridad. Guarda el
historial, calcula la disponibilidad, registra los incidentes y lo resume
todo en un único endpoint, `/estado`, que responde **200** si todo funciona y
**503** si algo falla. Así, desde fuera basta con vigilar una sola URL.

![Panel de Centinela](docs/panel.png)

Está escrito solo con la biblioteca estándar de Python (3.11 o posterior), así
que no hay nada que instalar. Cada app es un fichero TOML y cada tipo de
comprobación un módulo; las apps también se pueden añadir desde la web.

En el panel cada app es una tarjeta con sus servicios, y lo que falla sale
arriba. Cuando algo cae, explica qué significa el error («HTTP 502», «exited
(código 137)»…) y qué mirar en el servidor. Si varios fallos tienen la misma
causa (Docker parado, disco lleno, sin salida a internet), lo dice una vez.

Como corre en la misma máquina que vigila, también enseña cómo está esa
máquina (CPU, memoria, disco, temperatura) y cuándo ha estado apagada. Guarda
la disponibilidad a 24 h, 7, 30 y 90 días y la latencia con gráficas. El panel
pide clave; sin ella solo responde `/estado`, sin decir qué se vigila. En el
móvil se puede añadir a la pantalla de inicio.

## Probarlo

```sh
git clone https://github.com/javier-hernaez/centinela.git && cd centinela
python3 -m centinela demo
```

Abre <http://127.0.0.1:8020/>: verás apps ficticias con 90 días de historial
simulado y un incidente en curso. La clave para entrar es `demo-de-centinela`.
La demo no toca tu configuración ni hace peticiones a ningún sitio.

## Ponerlo en marcha

```sh
python3 -m centinela clave      # clave para entrar al panel y administrarlo (16 caracteres o más)
python3 -m centinela            # panel en http://127.0.0.1:8020/
```

La primera vez crea `~/.config/centinela/` (configuración) y
`~/.local/share/centinela/` (historial, clave y sesiones), solo legibles por
tu usuario. `python3 -m centinela rutas` te dice dónde están.

Para dejarlo como servicio que arranca solo y se reinicia si se cae:

```sh
deploy/instalar.sh
```

Crea un servicio systemd de usuario apuntando a esta carpeta. Centinela se
ejecuta en el propio servidor, fuera de Docker, a propósito: si Docker se cae,
Centinela sigue en pie y puede contarlo. Para leer el estado de los
contenedores, tu usuario tiene que estar en el grupo `docker`.

## Añadir lo que quieres vigilar

**Desde la web**, una vez dentro:

- *Añadir página*: nombre y URL, y queda vigilada.
- *Añadir app*: una app agrupa varias comprobaciones (su web, sus
  contenedores, su base de datos…). Se crea y luego se le añaden.
- *Descubrir*: lista los contenedores de Docker en marcha que nadie vigila y
  los añade con un clic.

**A mano**, con un fichero por app en `~/.config/centinela/apps/`. Los cambios
se aplican solos, sin reiniciar:

```toml
nombre = "Mi app"
grupo = "Aplicaciones"          # sección del panel
descripcion = "Qué hace, en una línea"

[[comprobacion]]
nombre = "web"
tipo = "http"
url = "https://app.ejemplo.com/healthz"

[[comprobacion]]
nombre = "contenedores"
tipo = "docker"
proyecto = "mi-app"             # todos los contenedores del proyecto de Compose
```

En [`ejemplos/`](ejemplos/) hay más. `activa = false` desactiva una app entera
o una sola comprobación. Si un fichero tiene un error, Centinela avisa en el
panel y sigue vigilando con la versión anterior. Las claves desconocidas se
rechazan, para que una errata no pase desapercibida.

### Tipos de comprobación

| tipo      | correcto si…                                                                | opciones |
|-----------|------------------------------------------------------------------------------|----------|
| `http`    | la URL responde 2xx/3xx (o el código indicado) y cumple lo que se le pida además: un texto, un valor de su JSON, una fecha de su JSON no muy antigua, un tiempo de respuesta máximo o días de validez del certificado | `url`, `estado_esperado`, `contiene`, `verificar_tls`, `campo_json`, `valor_json`, `campo_fecha`, `max_dias`, `latencia_maxima` (ms), `dias_certificado` |
| `docker`  | el contenedor, o todos los de un proyecto de Compose, están en marcha y sanos. Con un proyecto también echa en falta los servicios que otro necesita (`depends_on`) y los de `servicios` | `contenedor` o `proyecto`, `servicios`, `ignorar` |
| `tcp`     | el puerto acepta conexiones                                                  | `host`, `puerto` |
| `systemd` | la unidad está activa                                                        | `unidad`, `usuario` |
| `fichero` | el fichero se ha modificado hace menos de `horas_maximas` (26 por defecto) y contiene el texto pedido. Si es JSON, sus valores se ven en el detalle | `ruta`, `horas_maximas`, `contiene` |
| `latido`  | la propia tarea ha avisado hace menos de `cada_minutos` (más `margen_minutos`, 10 por defecto) | `clave`, `cada_minutos`, `margen_minutos` |

Las de tipo `fichero` enseñan lo que hay dentro, así que desde la web solo se
pueden añadir en las carpetas de `carpetas_ficheros` (en `centinela.toml`). En
los ficheros de `apps/`, escritos a mano, valen todas.

Una comprobación tiene que fallar dos rondas seguidas (configurable) para
abrir un incidente: así un fallo suelto no da una falsa alarma. También se abre
si falla a ratos (cinco de las últimas diez veces), y entonces no se cierra hasta
que responde bien cinco veces seguidas. Los incidentes
sobreviven a los reinicios de Centinela. El panel solo enseña los que siguen
abiertos; los resueltos cuentan para la disponibilidad, pero no se listan.

### Tareas que avisan ellas mismas

Para una tarea programada en otra máquina, o que no deja ningún fichero que
mirar, está el tipo `latido`: al terminar, la tarea llama a una dirección con
su clave. Si deja de llamar, o no llega a hacerlo nunca, salta la alarma; si
termina mal, puede avisar sin esperar al plazo.

```sh
mi-tarea && curl -fsS -m 10 --retry 5 http://127.0.0.1:8020/latido/CLAVE \
         || curl -fsS -m 10 -d "mensaje=disco lleno" http://127.0.0.1:8020/latido/CLAVE/fallo
```

La web propone una clave al azar al crear la comprobación y enseña la orden ya
montada. Esa dirección no pide sesión: la clave es el permiso, y solo sirve
para eso.

### Mantenimiento

Si sabes que algo va a dejar de responder un rato (una copia que para la app,
una actualización), dilo y no contará como caída ni para la disponibilidad:

```toml
nombre = "Mi app"
mantenimiento = ["04:00-04:30", "dom 06:00-08:00", "lun-vie 23:30-00:30"]
```

En `centinela.toml`, dentro de `[general]`, vale para todas las apps. Para algo
puntual, en la página de cada app hay botones para ponerla en mantenimiento
30 minutos, 2 o 12 horas. Un incidente que ya estaba abierto sigue abierto.

### En el mismo servidor que lo que vigila

Lo normal es que Centinela se ejecute en la misma máquina que las apps. Al
encender el servidor arranca antes que Docker, así que durante
`gracia_arranque` segundos (3 minutos por defecto) lo que aún no responde sale
como «Arrancando…» y no abre incidentes.

Mientras el servidor está apagado nadie comprueba nada: esos huecos salen en
gris, no cuentan para la disponibilidad y aparecen en la página *Servidor*
como paradas, distinguiendo si se apagó la máquina o solo Centinela. Lo que no
puede hacer es avisar de su propia caída; para eso hay que vigilar `/estado`
desde fuera.

## El endpoint `/estado`

```json
{
  "estado": "fallo",
  "fallan": ["Documentación/web"],
  "ultima_ronda": "2026-11-20T19:02:11+01:00",
  "avisos": [],
  "apps": [{"id": "documentacion", "nombre": "Documentación", "estado": "fallo", "comprobaciones": […]}]
}
```

Así responde con sesión iniciada o con `panel_publico = true`. Sin sesión y
con el panel privado, solo da el veredicto (`estado` y `ultima_ronda`) y el
mismo código 200/503, sin nombres de apps ni detalles de los fallos.

Responde con el último resultado guardado, sin lanzar comprobaciones en cada
petición: contesta al momento y no importa cuántas veces se consulte. Si el
bucle de comprobaciones se para, también da 503. Cualquier servicio de
monitorización externo (UptimeRobot, Better Stack, Healthchecks…) detecta el
503 sin más configuración.

Para publicarlo, pon delante tu proxy o túnel (Cloudflare Tunnel, Caddy,
nginx…) apuntando a `http://127.0.0.1:8020`, y su nombre en `dominios`. Si va
por HTTPS, la cookie de sesión se marca `Secure` y se manda HSTS gracias a
`X-Forwarded-Proto`.

![Detalle de una app](docs/detalle.png)

## Avisos

Centinela puede mandar un POST cuando algo cae o se recupera. Está apagado
hasta que se le da una dirección en `centinela.toml`:

```toml
[avisos]
url = "https://ntfy.sh/un-tema-dificil-de-adivinar"
formato = "texto"             # o "json", para un webhook propio
# autorizacion = "Bearer …"   # si el servicio la pide
```

Manda un solo mensaje por ronda con todo lo que ha cambiado, reintenta tres
veces y, si aun así no sale, lo dice en el panel. `python3 -m centinela
probar-aviso` envía uno de prueba. El mensaje lleva los nombres de lo que
falla: con un servicio público, elige un tema que nadie pueda adivinar.

## Entrar desde Timón

[Timón](https://github.com/javier-hernaez/timon) es un panel para llevar las
apps y los repos de un servidor. Si usas los dos, puede abrir Centinela con la
sesión ya iniciada. Comparten un secreto, que se crea en la carpeta de Timón:

```sh
python3 -m timon pase centinela --en ~/.local/share/centinela/timon
```

En su `timon.toml`, la app `centinela` lleva `pase = "/entrar/timon"`. Mientras
ese fichero no exista, Centinela no acepta a nadie por esta vía; para dejar de
aceptarlo, basta con borrarlo. La clave sigue funcionando como siempre.

Si en Timón se entra con una llave de acceso, conviene que no haya otra puerta
con solo una contraseña. Con esto en `centinela.toml`, desde fuera del servidor
únicamente se entra a través de Timón, y la clave vale solo en el propio equipo:

```toml
[general]
clave_desde_fuera = false
timon = "https://timon.ejemplo.com"
```

## Seguridad

- Escucha en `127.0.0.1`, y a lo que llega sin pasar por un proxy solo responde
  si se le llama por una dirección IP, `localhost` o uno de sus `dominios`: una
  web maliciosa no puede llegar a él apuntando su dominio a tu equipo.
- La clave se guarda con scrypt (64 MB por intento). Tras 5 fallos desde una red
  hay que esperar 15 minutos; cada red lleva su cuenta, así que nadie puede
  dejarte fuera a ti. En IPv6 se cuenta la red entera y no cada dirección.
- Cada sesión es un valor al azar en una cookie `HttpOnly`, `SameSite=Strict` y,
  por HTTPS, `__Host-`. En la base de datos solo queda su huella. Se cierra al
  salir, tras 7 días sin usarse, a los 30 en cualquier caso, y al cambiar la
  clave. `python3 -m centinela sesiones` dice quién tiene el panel abierto y,
  con `--cerrar`, las cierra todas.
- Los formularios llevan su propio token y no se aceptan desde otra web.
- Quién entra, quién falla y desde dónde queda en el registro del servicio.

## Configuración general

`~/.config/centinela/centinela.toml` (todo opcional):

| clave                | por defecto        | |
|----------------------|--------------------|---|
| `escuchar`           | `"127.0.0.1:8020"` | dirección del panel y de `/estado` |
| `intervalo`          | `30`               | segundos entre rondas |
| `fallos_para_alerta` | `2`                | rondas seguidas fallando para abrir un incidente |
| `tiempo_maximo`      | `5`                | segundos de espera por comprobación |
| `gracia_arranque`    | `180`              | segundos tras encender el servidor en los que lo que falla sale «Arrancando…» sin abrir incidentes (`0` lo desactiva) |
| `panel_publico`      | `false`            | con `true`, cualquiera ve el panel (para editar sigue haciendo falta la clave) |
| `grupos`             | `["Aplicaciones", "Webs", "Infraestructura"]` | orden de las secciones |
| `docker`             | `"/var/run/docker.sock"` | socket de la API de Docker |
| `mantenimiento`      | `[]`               | ventanas de mantenimiento comunes a todas las apps |
| `dominios`           | `[]`               | nombres por los que se entra a través de un túnel o proxy; si se pone alguno, no responde a otros |
| `clave_desde_fuera`  | `true`             | con `false`, desde fuera del servidor solo se entra con un pase de Timón |
| `timon`              |                    | la dirección de Timón, para el botón de la entrada |
| `carpetas_ficheros`  | `[]`               | carpetas en las que se puede añadir desde la web una comprobación `fichero` |

## Cómo está hecho

```
centinela/
  tipos/          un módulo por tipo de comprobación (campos + función que comprueba)
  config.py       lectura, validación y escritura de los ficheros TOML
  avisos.py       POST a una dirección externa cuando algo cambia (opcional)
  mantenimiento.py  ventanas en las que un fallo no cuenta
  monitor.py      rondas en paralelo, umbral de fallos, incidentes, recarga en caliente
  almacen.py      historial en SQLite: muestras 7 días, agregados por hora 400 días
  autenticacion.py  clave con scrypt, sesiones, CSRF, límite de intentos
  pases.py        entrada desde Timón con un pase firmado de un solo uso (opcional)
  sistema.py      estado de la máquina: arranque, carga, memoria, disco, temperatura
  explicaciones.py  qué comprueba cada tipo y qué significa cada fallo, en lenguaje llano
  web/            servidor HTTP, gráficas SVG y diagnóstico de causas comunes
  web/vistas/     las páginas HTML, una por módulo
  demo.py         apps ficticias e historial simulado
```

El panel no usa JavaScript: las gráficas son SVG generados en el servidor y
la página se sirve con una CSP que no permite scripts. Se actualiza solo cada
30 segundos.

Para tenerlo en el móvil como una app, ábrelo en el navegador y elige
«Añadir a pantalla de inicio»: se abre a pantalla completa, con su icono.

<img src="docs/movil.png" alt="Centinela en el móvil" width="300">

Añadir un tipo de comprobación es crear un módulo en `centinela/tipos/`
con una variable `TIPO` (sus campos y su función `comprobar`) y añadir su
nombre a `MODULOS`. La validación de los ficheros y el formulario de la web
salen de esos mismos campos.

## Línea de órdenes

```sh
python3 -m centinela              # servir (por defecto)
python3 -m centinela comprobar    # una ronda ahora; sale con 1 si algo falla
python3 -m centinela descubrir    # contenedores en marcha que nadie vigila
python3 -m centinela clave        # crear o cambiar la clave (--quitar la borra)
python3 -m centinela sesiones     # quién tiene el panel abierto (--cerrar las cierra)
python3 -m centinela probar-aviso # manda un aviso de prueba a [avisos]
python3 -m centinela rutas        # dónde están la configuración y los datos
python3 -m centinela demo         # panel de ejemplo
```

`--config-dir` y `--data-dir` (o `CENTINELA_CONFIG_DIR` y
`CENTINELA_DATA_DIR`) cambian las carpetas.

## Pruebas

```sh
python3 -m unittest
```
