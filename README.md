# Centinela

Panel para vigilar las aplicaciones y servicios de un servidor propio: páginas
web, contenedores de Docker, puertos y servicios de systemd. Guarda el
historial, calcula la disponibilidad, registra los incidentes y lo resume
todo en un único endpoint, `/estado`, que responde **200** si todo funciona y
**503** si algo falla. Así, desde fuera basta con vigilar una sola URL.

![Panel de Centinela](docs/panel.png)

- **Sin dependencias**: solo la biblioteca estándar de Python (3.11 o
  posterior). No hay nada que instalar ni que mantener actualizado.
- **Modular**: cada app es un fichero TOML y cada tipo de comprobación es un
  módulo. Añadir una app es crear un fichero o rellenar un formulario.
- **De un vistazo**: cada app es una tarjeta con sus servicios uno por línea
  (✓ funciona, ! ha fallado una vez, ✕ caída) y lo que falla sale primero.
- **Explica lo que pasa**: qué comprueba cada servicio, qué significa cada error
  («HTTP 502», «exited (código 137)», «unidad failed»…), qué hacer y, para quien
  administra, las órdenes con las que investigarlo en el servidor. Si muchos
  fallos tienen una causa común (Docker no responde, no se llega desde
  internet, disco lleno…), lo dice una vez.
- **Sabe que vive en el mismo servidor**: enseña cómo está la máquina (encendida
  desde, CPU, memoria, disco, temperatura), cuándo ha estado apagada y qué parte
  del tiempo se ha vigilado de verdad, y al encenderse da unos minutos a las
  apps para arrancar antes de dar nada por caído.
- **Estadísticas**: disponibilidad a 24 h, 7, 30 y 90 días, latencia (media,
  p95, máxima) con gráficas, barras de disponibilidad por hora o por día,
  incidentes en curso y datos técnicos de cada comprobación (certificado TLS,
  reinicios de contenedores…).
- **Cómodo en el móvil**: pestañas abajo, zonas táctiles grandes, todo lo que
  dicen las gráficas también en texto, y se puede añadir a la pantalla de
  inicio como una app.
- **Pensado para estar en internet**: el panel pide clave; sin ella solo
  responde `/estado`, y sin contar qué se vigila.

## Probarlo

```sh
git clone <este repositorio> && cd centinela
python3 -m centinela demo
```

Abre <http://127.0.0.1:8020/>: verás apps ficticias con 90 días de historial
simulado y un incidente en curso. La clave para entrar es `centinela-demo`. La
demo no toca tu configuración ni hace peticiones a ningún sitio.

## Ponerlo en marcha

```sh
python3 -m centinela clave      # clave para entrar al panel y administrarlo
python3 -m centinela            # panel en http://127.0.0.1:8020/
```

La primera vez crea `~/.config/centinela/` (configuración) y
`~/.local/share/centinela/` (historial, clave y secreto de sesión, solo
legibles por tu usuario). `python3 -m centinela rutas` te dice dónde están.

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
| `http`    | la URL responde 2xx/3xx (o el código indicado) y contiene el texto pedido   | `url`, `estado_esperado`, `contiene`, `verificar_tls` |
| `docker`  | el contenedor, o todos los de un proyecto de Compose, están en marcha y sanos | `contenedor` o `proyecto`, `ignorar` |
| `tcp`     | el puerto acepta conexiones                                                  | `host`, `puerto` |
| `systemd` | la unidad está activa                                                        | `unidad`, `usuario` |

Una comprobación tiene que fallar dos rondas seguidas (configurable) para
abrir un incidente: así un fallo suelto no da una falsa alarma. Los incidentes
sobreviven a los reinicios de Centinela. El panel solo enseña los que siguen
abiertos; los resueltos cuentan para la disponibilidad, pero no se listan.

### En el mismo servidor que lo que vigila

Lo normal es que Centinela se ejecute en la misma máquina que las apps, y eso
tiene consecuencias que el panel tiene en cuenta:

- **Al encender el servidor**, Centinela arranca antes que Docker y las apps.
  Durante `gracia_arranque` segundos (3 minutos por defecto) lo que aún no
  responde sale como «Arrancando…»: no abre incidentes ni cuenta en el
  historial. Si pasado ese tiempo sigue fallando, entonces sí es una caída.
- **Si el servidor se apaga**, nadie comprueba nada. Esos huecos salen en gris
  en las barras, no cuentan para la disponibilidad y aparecen en la página
  *Servidor* como paradas, diciendo si el servidor se apagó o solo se paró
  Centinela (se sabe comparando cuándo arrancó cada uno).
- **Centinela no puede avisar de su propia caída**: para enterarte también de
  eso, vigila `/estado` desde fuera (ver más abajo).
- **La máquina es un punto común**: la página *Servidor* enseña carga, memoria,
  disco y temperatura, y el panel avisa si alguna va justa.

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
nginx…) apuntando a `http://127.0.0.1:8020`. Si va por HTTPS, la cookie de
sesión se marca `Secure` automáticamente gracias a `X-Forwarded-Proto`.

![Detalle de una app](docs/detalle.png)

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

## Cómo está hecho

```
centinela/
  tipos/          un módulo por tipo de comprobación (campos + función que comprueba)
  config.py       lectura, validación y escritura de los ficheros TOML
  monitor.py      rondas en paralelo, umbral de fallos, incidentes, recarga en caliente
  almacen.py      historial en SQLite: muestras 7 días, agregados por hora 400 días
  autenticacion.py  clave con scrypt, sesión firmada con HMAC, CSRF, límite de intentos
  sistema.py      estado de la máquina: arranque, carga, memoria, disco, temperatura
  explicaciones.py  qué comprueba cada tipo y qué significa cada fallo, en lenguaje llano
  web/            servidor HTTP, páginas HTML, gráficas SVG y diagnóstico de causas comunes
  demo.py         apps ficticias e historial simulado
```

El panel no usa JavaScript: las gráficas son SVG generados en el servidor y
la página se sirve con una CSP que no permite scripts. Se actualiza solo cada
30 segundos.

Para tenerlo **en el móvil como una app**, ábrelo en el navegador y elige
«Añadir a pantalla de inicio»: se abre a pantalla completa, con su icono. La
sesión dura 30 días.

<img src="docs/movil.png" alt="Centinela en el móvil" width="300">

**Añadir un tipo de comprobación** es crear un módulo en `centinela/tipos/`
con una variable `TIPO` (sus campos y su función `comprobar`) y añadir su
nombre a `MODULOS`. La validación de los ficheros y el formulario de la web
salen de esos mismos campos.

## Línea de órdenes

```sh
python3 -m centinela              # servir (por defecto)
python3 -m centinela comprobar    # una ronda ahora; sale con 1 si algo falla
python3 -m centinela descubrir    # contenedores en marcha que nadie vigila
python3 -m centinela clave        # crear o cambiar la clave (--quitar la borra)
python3 -m centinela rutas        # dónde están la configuración y los datos
python3 -m centinela demo         # panel de ejemplo
```

`--config-dir` y `--data-dir` (o `CENTINELA_CONFIG_DIR` y
`CENTINELA_DATA_DIR`) cambian las carpetas.

## Pruebas

```sh
python3 -m unittest
```
