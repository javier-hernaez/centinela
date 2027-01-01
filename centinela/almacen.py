"""Historial de resultados en SQLite.

- `muestras`: cada resultado individual. Se guardan 7 días, para las
  gráficas finas y la lista de fallos recientes.
- `horas`: agregados por hora (total, correctos, latencia). Se guardan algo
  más de un año, para la disponibilidad a 30/90 días.
- `incidentes`: periodos en los que algo se ha dado por caído.
- `arranques`: cada vez que arranca Centinela, y cuándo se encendió el
  servidor en ese momento. Sirve para explicar los huecos del historial:
  si el servidor se reinició en medio, estuvo apagado.
- `latidos`: el último aviso de cada tarea vigilada por latido.
- `pausas`: apps puestas en mantenimiento a mano, y hasta cuándo.
- `sesiones`: quién tiene el panel abierto (ver autenticacion.py).

Las claves son las de las comprobaciones (`app/comprobación`); además, cada
ronda guarda una fila por app (`app`, correcta si lo están todas sus
comprobaciones) y otra global (`*`).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .tipos import Latido

RETENCION_MUESTRAS = 7 * 86400
RETENCION_HORAS = 400 * 86400
GLOBAL = "*"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS muestras (
    clave   TEXT    NOT NULL,
    ts      INTEGER NOT NULL,
    ok      INTEGER NOT NULL,
    ms      INTEGER,
    detalle TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS muestras_clave_ts ON muestras (clave, ts);

CREATE TABLE IF NOT EXISTS horas (
    clave   TEXT    NOT NULL,
    hora    INTEGER NOT NULL,
    total   INTEGER NOT NULL,
    ok      INTEGER NOT NULL,
    ms_suma INTEGER NOT NULL DEFAULT 0,
    ms_n    INTEGER NOT NULL DEFAULT 0,
    ms_max  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (clave, hora)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS incidentes (
    id      INTEGER PRIMARY KEY,
    clave   TEXT    NOT NULL,
    inicio  INTEGER NOT NULL,
    fin     INTEGER,
    detalle TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS incidentes_clave_inicio ON incidentes (clave, inicio);

CREATE TABLE IF NOT EXISTS arranques (
    inicio   INTEGER PRIMARY KEY,   -- cuándo arrancó Centinela
    servidor INTEGER                -- cuándo se había encendido el servidor
);

CREATE TABLE IF NOT EXISTS latidos (
    huella  TEXT    PRIMARY KEY,    -- SHA-256 de la clave: la clave no se guarda
    ts      INTEGER NOT NULL,
    ok      INTEGER NOT NULL,
    mensaje TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS esperas (
    huella TEXT    PRIMARY KEY,     -- de la misma clave que en `latidos`
    desde  INTEGER NOT NULL         -- cuándo se empezó a esperar su primer latido
);

CREATE TABLE IF NOT EXISTS pausas (
    app   TEXT    PRIMARY KEY,
    hasta INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sesiones (
    huella TEXT    PRIMARY KEY,     -- SHA-256 de la cookie: la cookie no se guarda
    clave  TEXT    NOT NULL,        -- huella de la clave con la que se abrió: si cambia, no vale
    creada INTEGER NOT NULL,
    usada  INTEGER NOT NULL,
    ip     TEXT    NOT NULL DEFAULT '',
    agente TEXT    NOT NULL DEFAULT ''
);
"""

# No hace falta escribir en la base de datos con cada página que se abre.
APUNTAR_USO = 5 * 60


@dataclass(frozen=True)
class Incidente:
    id: int
    clave: str
    inicio: int
    fin: int | None
    detalle: str

    @property
    def duracion(self) -> int:
        return (self.fin or int(time.time())) - self.inicio


@dataclass(frozen=True)
class Parada:
    """Hueco en el historial: nadie comprobó nada entre `inicio` y `fin`."""

    inicio: int
    fin: int
    # apagado: el servidor se apagó o se reinició · centinela: el servidor
    # siguió encendido y lo que se paró fue Centinela · desconocida
    causa: str

    @property
    def duracion(self) -> int:
        return self.fin - self.inicio


@dataclass(frozen=True)
class Sesion:
    creada: int
    usada: int
    ip: str
    agente: str


class Almacen:
    def __init__(self, ruta: Path | str):
        self._db = sqlite3.connect(str(ruta), check_same_thread=False, isolation_level=None)
        self._cerrojo = threading.Lock()
        with self._cerrojo:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(ESQUEMA)

    def cerrar(self) -> None:
        with self._cerrojo:
            self._db.close()

    def _consulta(self, sql: str, parametros=()) -> list[tuple]:
        with self._cerrojo:
            return self._db.execute(sql, parametros).fetchall()

    # --- escritura ---------------------------------------------------------

    def registrar(self, ts: int, filas: list[tuple[str, bool, int | None, str]]) -> None:
        """Guarda una ronda: (clave, ok, ms o None, detalle) por fila."""
        hora = ts - ts % 3600
        with self._cerrojo:
            self._db.execute("BEGIN")
            try:
                self._db.executemany(
                    "INSERT INTO muestras (clave, ts, ok, ms, detalle) VALUES (?, ?, ?, ?, ?)",
                    [(c, ts, int(ok), ms, d) for c, ok, ms, d in filas])
                self._db.executemany(
                    """INSERT INTO horas (clave, hora, total, ok, ms_suma, ms_n, ms_max)
                       VALUES (?, ?, 1, ?, ?, ?, ?)
                       ON CONFLICT (clave, hora) DO UPDATE SET
                         total = total + 1, ok = ok + excluded.ok,
                         ms_suma = ms_suma + excluded.ms_suma, ms_n = ms_n + excluded.ms_n,
                         ms_max = max(ms_max, excluded.ms_max)""",
                    [(c, hora, int(ok), ms or 0, int(ms is not None), ms or 0)
                     for c, ok, ms, _ in filas])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def abrir_incidente(self, clave: str, inicio: int, detalle: str) -> None:
        with self._cerrojo:
            self._db.execute(
                "INSERT INTO incidentes (clave, inicio, detalle) VALUES (?, ?, ?)",
                (clave, inicio, detalle))

    def cerrar_incidente(self, clave: str, fin: int) -> None:
        with self._cerrojo:
            self._db.execute(
                "UPDATE incidentes SET fin = ? WHERE clave = ? AND fin IS NULL", (fin, clave))

    def incidentes_abiertos(self) -> dict[str, Incidente]:
        filas = self._consulta(
            "SELECT id, clave, inicio, fin, detalle FROM incidentes WHERE fin IS NULL")
        return {f[1]: Incidente(*f) for f in filas}

    def registrar_arranque(self, inicio: int, servidor: int | None) -> None:
        with self._cerrojo:
            self._db.execute("INSERT OR REPLACE INTO arranques (inicio, servidor) VALUES (?, ?)",
                             (inicio, servidor))

    def registrar_latido(self, huella: str, latido: Latido) -> None:
        with self._cerrojo:
            self._db.execute("INSERT OR REPLACE INTO latidos (huella, ts, ok, mensaje) VALUES (?, ?, ?, ?)",
                             (huella, latido.ts, int(latido.ok), latido.mensaje))

    def esperar_latidos(self, huellas: set[str], ahora: int) -> None:
        """Apunta desde cuándo se espera cada latido y olvida los que ya no se vigilan."""
        with self._cerrojo:
            guardadas = {h for h, in self._db.execute("SELECT huella FROM esperas")}
            self._db.executemany("DELETE FROM esperas WHERE huella = ?",
                                 [(h,) for h in guardadas - huellas])
            self._db.executemany("INSERT INTO esperas (huella, desde) VALUES (?, ?)",
                                 [(h, ahora) for h in huellas - guardadas])

    def pausar(self, app_id: str, hasta: int) -> None:
        with self._cerrojo:
            self._db.execute("INSERT OR REPLACE INTO pausas (app, hasta) VALUES (?, ?)",
                             (app_id, hasta))

    def reanudar(self, app_id: str) -> None:
        with self._cerrojo:
            self._db.execute("DELETE FROM pausas WHERE app = ?", (app_id,))

    def abrir_sesion(self, huella: str, clave: str, ip: str, agente: str, limites: tuple[int, int]) -> None:
        ahora = int(time.time())
        with self._cerrojo:
            self._db.execute("DELETE FROM sesiones WHERE creada < ? OR usada < ? OR clave <> ?", (*limites, clave))
            self._db.execute("INSERT INTO sesiones (huella, clave, creada, usada, ip, agente) VALUES (?, ?, ?, ?, ?, ?)",
                             (huella, clave, ahora, ahora, ip, agente))

    def usar_sesion(self, huella: str, clave: str, limites: tuple[int, int]) -> bool:
        """True si la sesión vale. Apunta que se ha usado, como mucho cada pocos minutos."""
        ahora = int(time.time())
        filas = self._consulta("SELECT usada FROM sesiones WHERE huella = ? AND clave = ? AND creada >= ? AND usada >= ?",
                               (huella, clave, *limites))
        if filas and ahora - filas[0][0] >= APUNTAR_USO:
            with self._cerrojo:
                self._db.execute("UPDATE sesiones SET usada = ? WHERE huella = ?", (ahora, huella))
        return bool(filas)

    def cerrar_sesiones(self, huella: str | None = None) -> int:
        """Cierra una sesión o, sin decir cuál, todas. Devuelve cuántas había."""
        with self._cerrojo:
            if huella is None:
                return self._db.execute("DELETE FROM sesiones").rowcount
            return self._db.execute("DELETE FROM sesiones WHERE huella = ?", (huella,)).rowcount

    def sesiones(self, clave: str, limites: tuple[int, int]) -> list[Sesion]:
        return [Sesion(*f) for f in self._consulta(
            "SELECT creada, usada, ip, agente FROM sesiones WHERE clave = ? AND creada >= ? AND usada >= ? "
            "ORDER BY usada DESC", (clave, *limites))]

    def purgar(self, ahora: int) -> None:
        with self._cerrojo:
            self._db.execute("DELETE FROM muestras WHERE ts < ?", (ahora - RETENCION_MUESTRAS,))
            self._db.execute("DELETE FROM horas WHERE hora < ?", (ahora - RETENCION_HORAS,))
            self._db.execute("DELETE FROM incidentes WHERE fin < ?", (ahora - RETENCION_HORAS,))
            self._db.execute("DELETE FROM arranques WHERE inicio < ?", (ahora - RETENCION_HORAS,))
            # El último latido de una tarea que aún se vigila no se olvida, por viejo que sea:
            # sin él parecería recién creada y volvería a estar en verde.
            self._db.execute("DELETE FROM latidos WHERE ts < ? AND huella NOT IN (SELECT huella FROM esperas)",
                             (ahora - RETENCION_HORAS,))
            self._db.execute("DELETE FROM pausas WHERE hasta < ?", (ahora,))

    # --- lectura -----------------------------------------------------------

    def disponibilidad(self, claves: list[str], desde: int) -> dict[str, float | None]:
        """Fracción de comprobaciones correctas desde `desde` (None si no hay datos)."""
        if not claves:
            return {}
        marcas = ",".join("?" * len(claves))
        filas = self._consulta(
            f"SELECT clave, SUM(ok), SUM(total) FROM horas "  # nosemgrep: solo marcadores «?»
            f"WHERE clave IN ({marcas}) AND hora >= ? GROUP BY clave",
            (*claves, desde - desde % 3600))
        resultado: dict[str, float | None] = {c: None for c in claves}
        for clave, ok, total in filas:
            resultado[clave] = ok / total if total else None
        return resultado

    def por_dias(self, claves: list[str], dias: int, hoy: date | None = None
                 ) -> dict[str, list[tuple[date, float | None]]]:
        """Disponibilidad diaria (en hora local) de los últimos `dias` días."""
        hoy = hoy or date.today()
        primero = hoy - timedelta(days=dias - 1)
        desde = int(datetime.combine(primero, datetime.min.time()).timestamp())
        acumulado: dict[str, dict[date, list[int]]] = {c: {} for c in claves}
        if claves:
            marcas = ",".join("?" * len(claves))
            filas = self._consulta(
                f"SELECT clave, hora, ok, total FROM horas "  # nosemgrep: solo marcadores «?»
                f"WHERE clave IN ({marcas}) AND hora >= ?", (*claves, desde))
            for clave, hora, ok, total in filas:
                dia = datetime.fromtimestamp(hora).date()
                par = acumulado[clave].setdefault(dia, [0, 0])
                par[0] += ok
                par[1] += total
        resultado = {}
        for clave in claves:
            serie = []
            for i in range(dias):
                dia = primero + timedelta(days=i)
                ok, total = acumulado[clave].get(dia, (0, 0))
                serie.append((dia, ok / total if total else None))
            resultado[clave] = serie
        return resultado

    def por_horas(self, claves: list[str], tramos: int, horas: int = 1,
                  ahora: int | None = None) -> dict[str, list[tuple[int, float | None]]]:
        """Disponibilidad en `tramos` tramos de `horas` horas; el último incluye la hora actual.

        Devuelve, por clave, (inicio del tramo, disponibilidad o None si no hay datos).
        """
        ahora = int(time.time()) if ahora is None else ahora
        paso = horas * 3600
        fin = ahora - ahora % 3600 + 3600
        desde = fin - tramos * paso
        acumulado: dict[str, dict[int, list[int]]] = {c: {} for c in claves}
        if claves:
            marcas = ",".join("?" * len(claves))
            filas = self._consulta(
                f"SELECT clave, (hora - ?) / ?, SUM(ok), SUM(total) FROM horas "  # nosemgrep: solo «?»
                f"WHERE clave IN ({marcas}) AND hora >= ? AND hora < ? GROUP BY 1, 2",
                (desde, paso, *claves, desde, fin))
            for clave, i, ok, total in filas:
                acumulado[clave][int(i)] = [ok, total]
        resultado = {}
        for clave in claves:
            serie = []
            for i in range(tramos):
                ok, total = acumulado[clave].get(i, (0, 0))
                serie.append((desde + i * paso, ok / total if total else None))
            resultado[clave] = serie
        return resultado

    def latencias(self, clave: str, desde: int, puntos: int = 96
                  ) -> list[tuple[int, float | None]]:
        """Latencia media en `puntos` tramos iguales desde `desde` hasta ahora."""
        ahora = int(time.time())
        paso = max(60, (ahora - desde) // puntos)
        if ahora - desde <= RETENCION_MUESTRAS:
            filas = self._consulta(
                "SELECT (ts - ?) / ?, AVG(ms) FROM muestras "
                "WHERE clave = ? AND ts >= ? AND ms IS NOT NULL GROUP BY 1",
                (desde, paso, clave, desde))
        else:
            filas = self._consulta(
                "SELECT (hora - ?) / ?, SUM(ms_suma) * 1.0 / SUM(ms_n) FROM horas "
                "WHERE clave = ? AND hora >= ? AND ms_n > 0 GROUP BY 1",
                (desde, paso, clave, desde))
        valores = {int(i): v for i, v in filas}
        return [(desde + i * paso, valores.get(i)) for i in range(puntos)]

    def resumen_latencia(self, clave: str, desde: int) -> dict[str, int] | None:
        """Media, mediana, p95 y máximo de la latencia (solo dentro de la retención fina)."""
        valores = sorted(v for (v,) in self._consulta(
            "SELECT ms FROM muestras WHERE clave = ? AND ts >= ? AND ms IS NOT NULL",
            (clave, desde)))
        if not valores:
            return None
        n = len(valores)
        return {
            "media": round(sum(valores) / n),
            "p50": valores[n // 2],
            "p95": valores[min(n - 1, int(n * 0.95))],
            "max": valores[-1],
        }

    def incidentes(self, claves: list[str] | None = None, limite: int = 20,
                   solo_abiertos: bool = False) -> list[Incidente]:
        abiertos = " AND fin IS NULL" if solo_abiertos else ""
        if claves is None:
            filas = self._consulta(
                f"SELECT id, clave, inicio, fin, detalle FROM incidentes "  # nosemgrep: texto fijo
                f"WHERE 1{abiertos} ORDER BY inicio DESC LIMIT ?", (limite,))
        elif not claves:
            return []
        else:
            marcas = ",".join("?" * len(claves))
            filas = self._consulta(
                f"SELECT id, clave, inicio, fin, detalle FROM incidentes "  # nosemgrep: solo «?»
                f"WHERE clave IN ({marcas}){abiertos} ORDER BY inicio DESC LIMIT ?",
                (*claves, limite))
        return [Incidente(*f) for f in filas]

    def paradas(self, desde: int, minimo: int) -> list[Parada]:
        """Huecos de más de `minimo` segundos entre rondas, desde `desde` (de más reciente a más antiguo).

        Solo llega hasta donde se guardan las muestras (7 días).
        """
        filas = self._consulta(
            "SELECT anterior, ts FROM (SELECT ts, LAG(ts) OVER (ORDER BY ts) AS anterior "
            "FROM muestras WHERE clave = ? AND ts >= ?) WHERE ts - anterior > ? "
            "ORDER BY ts DESC", (GLOBAL, desde, minimo))
        if not filas:
            return []
        arranques = self._consulta("SELECT inicio, servidor FROM arranques WHERE inicio >= ?",
                                   (min(a for a, _ in filas),))
        paradas = []
        for inicio, fin in filas:
            # Centinela arrancó dentro del hueco (o justo al final).
            candidatos = [srv for ini, srv in arranques if inicio < ini <= fin + 600]
            if any(srv is not None and srv > inicio for srv in candidatos):
                causa = "apagado"
            elif candidatos:
                causa = "centinela"
            else:
                causa = "desconocida"
            paradas.append(Parada(inicio, fin, causa))
        return paradas

    def latido(self, huella: str) -> Latido | None:
        filas = self._consulta("SELECT ts, ok, mensaje FROM latidos WHERE huella = ?", (huella,))
        return Latido(filas[0][0], bool(filas[0][1]), filas[0][2]) if filas else None

    def latido_desde(self, huella: str) -> int | None:
        """Cuándo se empezó a esperar el primer latido de esa clave."""
        filas = self._consulta("SELECT desde FROM esperas WHERE huella = ?", (huella,))
        return filas[0][0] if filas else None

    def pausas(self, ahora: int) -> dict[str, int]:
        """Apps en mantenimiento puesto a mano → hasta cuándo."""
        return dict(self._consulta("SELECT app, hasta FROM pausas WHERE hasta > ?", (ahora,)))

    def primera_ronda(self) -> int | None:
        (ts,), = self._consulta("SELECT MIN(ts) FROM muestras WHERE clave = ?", (GLOBAL,))
        return ts

    def fallos_recientes(self, clave: str, limite: int = 10) -> list[tuple[int, str]]:
        return self._consulta(
            "SELECT ts, detalle FROM muestras WHERE clave = ? AND ok = 0 "
            "ORDER BY ts DESC LIMIT ?", (clave, limite))

    def funciona_desde(self, clave: str) -> int | None:
        """Fin del último incidente o, si no hubo ninguno, primer registro guardado."""
        (fin,), = self._consulta("SELECT MAX(fin) FROM incidentes WHERE clave = ?", (clave,))
        if fin is not None:
            return fin
        (primero,), = self._consulta("SELECT MIN(ts) FROM muestras WHERE clave = ?", (clave,))
        (primera_hora,), = self._consulta("SELECT MIN(hora) FROM horas WHERE clave = ?", (clave,))
        candidatos = [x for x in (primero, primera_hora) if x is not None]
        return min(candidatos) if candidatos else None
