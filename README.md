# Centinela

Vigila las aplicaciones desplegadas en el servidor y lo resume en un único
endpoint: `GET /estado` responde **200** si todo está bien y **503** si alguna
app activa falla. Desde fuera basta con monitorizar esa URL.

Solo usa la biblioteca estándar de Python (3.11 o posterior): no hay nada que
instalar.

## Qué comprueba

Cada `[[app]]` del fichero de configuración agrupa varias comprobaciones:

| tipo      | correcto si…                                                                 |
|-----------|-------------------------------------------------------------------------------|
| `http`    | la URL responde 2xx/3xx (o `estado_esperado`) y, si se indica, `contiene` el texto |
| `docker`  | el contenedor (`contenedor`) o todos los de un proyecto Compose (`proyecto`) están en marcha y, si tienen healthcheck, *healthy* |
| `tcp`     | el puerto acepta conexiones                                                   |
| `systemd` | la unidad está `active` (`usuario = true` para las de `systemctl --user`)     |

Una comprobación tiene que fallar `fallos_para_alerta` rondas seguidas (2 por
defecto) para que cuente como caída, así un fallo suelto no da una falsa alarma.
El endpoint devuelve el último resultado guardado. No lanza comprobaciones en cada
petición, así que responde al momento y no pasa nada si alguien lo consulta
muy a menudo. Si el bucle de comprobaciones se queda parado, también da 503.

## Configuración

El fichero es `centinela.toml`, junto al código (otra ruta con `--config` o
`CENTINELA_CONFIG`). No va en git porque tiene las URL reales de cada máquina.
`centinela.example.toml` documenta todas las opciones.

- **Activar o desactivar**: `activa = false` en una `[[app]]` deja de vigilarla
  entera; en una `[[app.comprobacion]]`, solo esa comprobación.
- Los cambios se aplican solos en la siguiente ronda, sin reiniciar el
  servicio (salvo `escuchar`). Si el fichero tiene un error, se sigue con la
  configuración anterior y el error aparece en `avisos` y en el registro.
- Las claves desconocidas se rechazan, para que una errata (`activo` por
  `activa`) no pase desapercibida.

```sh
python3 -m centinela comprobar   # una ronda ahora mismo; sale con 1 si algo falla
python3 -m centinela descubrir   # contenedores en marcha que no están en la configuración
```

Usa `descubrir` después de desplegar una app nueva para ver si te falta añadirla.

## Endpoint

- `GET /estado` (también `HEAD`): JSON con `estado` (`ok`/`fallo`), `fallan`
  (lista `App/comprobación`), `ultima_ronda`, `avisos` y el detalle por app.
- `GET /`: la misma información en una página que se recarga cada 30 s.

Los detalles no incluyen direcciones internas ni trazas de error, solo qué ha
fallado («HTTP 503», «conexión rechazada», «worker: exited (código 1)»).

Escucha en `127.0.0.1:8020`. Para publicarlo, añade en el túnel de Cloudflare
un nombre público que apunte a `http://localhost:8020` y monitoriza
`https://<ese nombre>/estado` desde fuera (con UptimeRobot, Healthchecks,
Better Stack o el que prefieras: todos detectan el 503).

## Servicio

Va como servicio systemd de usuario, fuera de Docker: si Docker se cae,
Centinela sigue en pie y lo dice.

```sh
cp deploy/centinela.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now centinela
journalctl --user -u centinela -f    # caídas y recuperaciones
```

Para arrancar sin sesión iniciada hace falta `loginctl enable-linger`. Para
leer el estado de los contenedores, el usuario tiene que estar en el grupo
`docker`.

## Pruebas

```sh
python3 -m unittest
```
