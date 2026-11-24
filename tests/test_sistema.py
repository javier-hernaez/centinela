import tempfile
import time
import unittest
from pathlib import Path

from centinela import sistema


class TestSistema(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.base = Path(carpeta.name)
        self.proc = self.base / "proc"
        self.termicas = self.base / "thermal"
        self.proc.mkdir()
        self.termicas.mkdir()

    def zona(self, n: int, tipo: str, milesimas: int):
        z = self.termicas / f"thermal_zone{n}"
        z.mkdir()
        (z / "type").write_text(tipo + "\n")
        (z / "temp").write_text(f"{milesimas}\n")

    def test_lee_arranque_carga_memoria_y_temperatura(self):
        (self.proc / "uptime").write_text("600.50 1200.00\n")
        (self.proc / "loadavg").write_text("0.10 0.50 0.40 1/200 1234\n")
        (self.proc / "meminfo").write_text(
            "MemTotal:       16000000 kB\nMemFree:  1000 kB\nMemAvailable:    1000000 kB\n")
        self.zona(0, "acpitz", 30000)
        self.zona(1, "x86_pkg_temp", 92000)

        s = sistema.leer(None, self.proc, self.termicas)
        self.assertAlmostEqual(s.arranque, time.time() - 600.5, delta=2)
        medidas = {m.nombre: m for m in s.medidas}
        self.assertEqual(medidas["Carga de la CPU"].valor.split()[0], "0,50")
        self.assertEqual(medidas["Memoria"].nivel, "aviso")        # 15/16 en uso
        temperatura = medidas["Temperatura de la CPU"]
        self.assertEqual((temperatura.valor, temperatura.nivel), ("92 °C", "grave"))
        self.assertIn("Disco", medidas)
        self.assertEqual({m.nombre for m in s.avisos}, {"Memoria", "Temperatura de la CPU"})

    def test_sin_proc_no_falla(self):
        s = sistema.leer(None, self.base / "no-existe", self.base / "tampoco")
        self.assertIsNone(s.arranque)
        self.assertEqual([m.nombre for m in s.medidas], ["Disco"])


if __name__ == "__main__":
    unittest.main()
