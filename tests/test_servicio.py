import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))
import servicio  # noqa: E402

CONFIG = dict(servicio.POR_DEFECTO)


class Decidir(unittest.TestCase):
    def prueba(self, esperado, cpu, gpu, maximo=False, segundos=0, **cambios):
        self.assertIs(servicio.decidir({**CONFIG, **cambios}, cpu, gpu, maximo, segundos), esperado)

    def test_inteligente(self):
        self.prueba(False, 84, None)
        self.prueba(True, 85, None)
        self.prueba(True, 50, 78)
        self.prueba(True, 75, None, maximo=True, segundos=100)
        self.prueba(True, 60, 50, maximo=True, segundos=10)
        self.prueba(True, 60, 70, maximo=True, segundos=100)
        self.prueba(False, 60, 50, maximo=True, segundos=45)

    def test_sin_sensor_manda_la_bios(self):
        self.prueba(False, None, 90, maximo=True)

    def test_modos_fijos(self):
        self.prueba(False, 99, 99, modo="auto")
        self.prueba(True, 30, None, modo="maximo")


class Validar(unittest.TestCase):
    def test_rechaza_valores_malos(self):
        for cambios in ({"modo": "x"}, {"sube_cpu": 120}, {"sube_cpu": "85"},
                        {"sube_cpu": True}, {"sube_cpu": 72}):
            with self.assertRaises(ValueError, msg=cambios):
                servicio.validar({**CONFIG, **cambios})


class ServicioReal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        raiz = Path(self.tmp.name)
        self.hp = raiz / "sys/devices/platform/hp-wmi/hwmon/hwmon5"
        cpu = raiz / "sys/class/hwmon/hwmon2"
        self.hp.mkdir(parents=True)
        cpu.mkdir(parents=True)
        (self.hp / "pwm1_enable").write_text("2")
        (self.hp / "fan1_input").write_text("2398")
        (self.hp / "fan2_input").write_text("2211")
        (cpu / "name").write_text("k10temp")
        (cpu / "temp1_input").write_text("55000")
        self.config = raiz / "config.json"
        self.socket = str(raiz / "s.sock")
        self.proceso = subprocess.Popen(
            [sys.executable, str(SRC / "servicio.py")], stdout=subprocess.DEVNULL,
            env={**os.environ, "OMEN_SYS": str(raiz / "sys"), "OMEN_SOCKET": self.socket,
                 "OMEN_CONFIG": str(self.config)})
        self.addCleanup(self.parar)
        for _ in range(100):
            if os.path.exists(self.socket):
                break
            time.sleep(0.05)
        time.sleep(0.2)

    def parar(self):
        self.proceso.send_signal(signal.SIGTERM)
        self.proceso.wait(5)

    def pedir(self, datos):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(self.socket)
            s.sendall(datos if isinstance(datos, bytes) else json.dumps(datos).encode() + b"\n")
            return json.loads(s.makefile().readline())

    def pwm(self):
        return (self.hp / "pwm1_enable").read_text()

    def test_ciclo_completo(self):
        estado = self.pedir({})
        self.assertEqual((estado["cpu"], estado["gpu"], estado["rpm"]), (55, None, [2398, 2211]))
        self.assertTrue(self.pedir({"cambios": {"modo": "maximo"}})["al_maximo"])
        self.assertEqual(self.pwm(), "0")
        self.assertFalse(self.pedir({"cambios": {"modo": "inteligente"}})["al_maximo"])
        self.assertEqual(self.pwm(), "2")
        self.pedir({"cambios": {"modo": "maximo"}})
        self.pedir({"cambios": {"modo": "auto"}})
        self.assertEqual(self.pwm(), "2")
        self.pedir({"cambios": {"modo": "maximo", "sube_cpu": 90}})
        self.assertEqual(json.loads(self.config.read_text())["sube_cpu"], 90)
        self.parar()
        self.assertEqual(self.pwm(), "2")

    def test_peticiones_malas_no_lo_tumban(self):
        for mala in (b"basura\n", b"[]\n", b"\n", b"\xff\n", {"cambios": {"otra": 1}},
                     {"cambios": 3}, {"cambios": {"sube_cpu": 500}}, {"cambios": {"modo": []}}):
            self.assertFalse(self.pedir(mala)["ok"], mala)
        self.assertTrue(self.pedir({})["ok"])


if __name__ == "__main__":
    unittest.main()
