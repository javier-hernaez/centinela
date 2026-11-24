"""Estado del propio servidor: arranque, carga, memoria, disco y temperatura.

Centinela suele ejecutarse en la misma máquina que lo que vigila. Si esa
máquina va justa de memoria o de disco, o se acaba de encender, todo lo
demás lo nota a la vez; por eso el panel enseña también cómo está ella.

Se lee de /proc y /sys (Linux). Lo que no se pueda leer en otro sistema se
queda fuera sin más.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

PROC = Path("/proc")
TERMICAS = Path("/sys/class/thermal")
# Sensores que miden la CPU, por orden de preferencia.
SENSORES_CPU = ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "k10temp", "coretemp", "acpitz")


@dataclass(frozen=True)
class Medida:
    nombre: str
    valor: str
    fraccion: float | None      # de 0 a 1, para dibujar la barra
    nivel: str                  # ok | aviso | grave
    explicacion: str


@dataclass(frozen=True)
class Sistema:
    arranque: float | None
    medidas: tuple[Medida, ...]

    @property
    def avisos(self) -> list[Medida]:
        return [m for m in self.medidas if m.nivel != "ok"]


def arranque(proc: Path = PROC) -> float | None:
    """Momento (epoch) en que se encendió el servidor."""
    try:
        segundos = float((proc / "uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return time.time() - segundos


def leer(carpeta_datos: Path | None = None, proc: Path = PROC,
         termicas: Path = TERMICAS) -> Sistema:
    medidas = [m for m in (_carga(proc), _memoria(proc), *_discos(carpeta_datos),
                           _temperatura(termicas)) if m]
    return Sistema(arranque(proc), tuple(medidas))


def _nivel(fraccion: float, aviso: float, grave: float) -> str:
    return "grave" if fraccion >= grave else "aviso" if fraccion >= aviso else "ok"


def _num(valor: float, decimales: int = 1) -> str:
    return f"{valor:.{decimales}f}".replace(".", ",")


def _gb(octetos: float) -> str:
    return f"{_num(octetos / 2**30)} GB"


def _carga(proc: Path) -> Medida | None:
    try:
        carga = float((proc / "loadavg").read_text().split()[1])  # media de 5 minutos
    except (OSError, ValueError, IndexError):
        return None
    nucleos = os.cpu_count() or 1
    fraccion = carga / nucleos
    return Medida(
        "Carga de la CPU", f"{_num(carga, 2)} con {nucleos} núcleos", min(1.0, fraccion),
        _nivel(fraccion, 1.0, 2.0),
        f"Media de los últimos 5 minutos. Hasta {nucleos} (uno por núcleo) el procesador da "
        "abasto; por encima, hay procesos esperando turno y todo responde más lento.")


def _memoria(proc: Path) -> Medida | None:
    try:
        datos = {}
        for linea in (proc / "meminfo").read_text().splitlines():
            clave, _, resto = linea.partition(":")
            datos[clave] = int(resto.split()[0]) * 1024
        total, disponible = datos["MemTotal"], datos["MemAvailable"]
    except (OSError, ValueError, KeyError, IndexError):
        return None
    usada = total - disponible
    fraccion = usada / total if total else 0.0
    return Medida(
        "Memoria", f"{_gb(usada)} de {_gb(total)}", fraccion, _nivel(fraccion, 0.85, 0.95),
        "Memoria en uso por los programas (sin contar la caché, que se libera sola). Si se "
        "agota, el sistema mata procesos para seguir vivo: los contenedores afectados acaban "
        "con el código 137.")


def _discos(carpeta_datos: Path | None) -> list[Medida]:
    rutas = [Path("/")]
    if carpeta_datos is not None:
        try:
            if carpeta_datos.stat().st_dev != Path("/").stat().st_dev:
                rutas.append(carpeta_datos)
        except OSError:
            pass
    medidas = []
    for ruta in rutas:
        try:
            uso = shutil.disk_usage(ruta)
        except OSError:
            continue
        fraccion = uso.used / uso.total if uso.total else 0.0
        nombre = "Disco" if ruta == Path("/") else "Disco del historial"
        medidas.append(Medida(
            nombre, f"{_gb(uso.used)} de {_gb(uso.total)} ({round(fraccion * 100)} %)",
            fraccion, _nivel(fraccion, 0.85, 0.95),
            "Con el disco lleno, Docker, las bases de datos y los registros no pueden escribir "
            "y las apps empiezan a fallar de formas raras."))
    return medidas


def _temperatura(termicas: Path) -> Medida | None:
    lecturas: dict[str, float] = {}
    try:
        zonas = sorted(termicas.glob("thermal_zone*"))
    except OSError:
        return None
    for zona in zonas:
        try:
            tipo = (zona / "type").read_text().strip()
            grados = int((zona / "temp").read_text().strip()) / 1000
        except (OSError, ValueError):
            continue
        if 0 < grados < 150:
            lecturas[tipo] = max(grados, lecturas.get(tipo, 0))
    if not lecturas:
        return None
    grados = next((lecturas[s] for s in SENSORES_CPU if s in lecturas), max(lecturas.values()))
    return Medida(
        "Temperatura de la CPU", f"{round(grados)} °C", min(1.0, grados / 100),
        _nivel(grados, 80, 90),
        "Por encima de unos 90 °C el procesador baja su velocidad para no quemarse, y todo va "
        "más lento. Suele deberse a polvo, a un ventilador parado o a poca ventilación.")
