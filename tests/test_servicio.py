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


class Curva(unittest.TestCase):
    def test_interpola_y_respeta_extremos(self):
        curva = [30, 40, 50, 60, 80, 100]
        for temperatura, esperado in ((None, 30), (20, 30), (40, 30), (45, 35), (85, 90), (99, 100)):
            self.assertEqual(servicio.velocidad(curva, temperatura), esperado)

    def test_suavizar(self):
        self.assertEqual(servicio.suavizar(None, 60), 60)
        self.assertEqual(servicio.suavizar(60, 80), 70)
        self.assertEqual(servicio.suavizar(80, 50), 79)
        self.assertIsNone(servicio.suavizar(80, None))


class Decidir(unittest.TestCase):
    def prueba(self, esperado, cpu, gpu, modo="manual"):
        self.assertEqual(servicio.decidir({**CONFIG, "modo": modo}, cpu, gpu, cpu, gpu), esperado)

    def test_manual(self):
        self.prueba((45, 30), 60, None)
        self.prueba((30, 65), 40, 70)

    def test_protecciones(self):
        self.prueba("auto", None, 90)
        self.prueba("maximo", 92, None)
        self.prueba("maximo", 50, 85)

    def test_modos_fijos(self):
        self.prueba("auto", 99, 99, "auto")
        self.prueba("maximo", 30, None, "maximo")


class Validar(unittest.TestCase):
    def test_rechaza_valores_malos(self):
        bien = [30, 40, 50, 60, 80, 100]
        for curva in (bien[:5], [0] + bien[1:], bien[:5] + [101], [30, 60, 50, 60, 80, 100],
                      ["30"] + bien[1:], [30.0] + bien[1:], None, 5):
            with self.assertRaises(ValueError, msg=curva):
                servicio.validar({**CONFIG, "curva_cpu": curva})
        with self.assertRaises(ValueError):
            servicio.validar({**CONFIG, "modo": "x"})

    def test_tope(self):
        self.assertEqual(servicio.validar({**CONFIG, "tope": 80})["tope"], 80)
        for tope in (0, 105, 80.0, "80", True, []):
            with self.assertRaises(ValueError, msg=tope):
                servicio.validar({**CONFIG, "tope": tope})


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
        self.perfil = raiz / "sys/firmware/acpi/platform_profile"
        self.perfil.parent.mkdir(parents=True)
        self.perfil.write_text("balanced")
        self.temperatura = cpu / "temp1_input"
        self.modulo = raiz / "sys/devices/platform/omen_ventiladores/objetivo"
        self.config = raiz / "config.json"
        self.config.write_text('{"modo": "inteligente", "sube_cpu": 85}')
        self.socket = str(raiz / "s.sock")
        self.tope = raiz / "tope"
        self.tope.write_text("95")
        self.ryzenadj = raiz / "bin/ryzenadj"
        self.ryzenadj.parent.mkdir()
        self.ryzenadj.write_text(f"""#!/bin/sh
case "$1" in
--info) echo "| THM LIMIT CORE      |    $(cat {self.tope}).000 | tctl-temp |" ;;
*) printf %s "${{1#--tctl-temp=}}" > {self.tope}; echo "Successfully set tctl_temp to 1" ;;
esac
""")
        self.ryzenadj.chmod(0o755)
        self.proceso = subprocess.Popen(
            [sys.executable, str(SRC / "servicio.py")], stdout=subprocess.DEVNULL,
            env={**os.environ, "OMEN_SYS": str(raiz / "sys"), "OMEN_SOCKET": self.socket,
                 "OMEN_CONFIG": str(self.config),
                 "PATH": f"{self.ryzenadj.parent}:{os.environ['PATH']}"})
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

    def crear_modulo(self):
        self.modulo.parent.mkdir(parents=True)
        self.modulo.write_text("0 0")

    def test_modos(self):
        self.crear_modulo()
        estado = self.pedir({})
        self.assertEqual((estado["cpu"], estado["gpu"], estado["rpm"]), (55, None, [2398, 2211]))
        self.assertEqual(estado["config"]["modo"], "manual")  # Migrado de la versión anterior.
        self.pedir({"cambios": {"modo": "maximo"}})
        self.assertEqual((self.pwm(), self.modulo.read_text()), ("2", "55 57"))
        curva = [40, 40, 40, 60, 80, 100]
        self.pedir({"cambios": {"modo": "manual", "curva_cpu": curva}})
        self.assertEqual((self.pwm(), self.modulo.read_text()), ("2", "22 17"))
        self.assertEqual(json.loads(self.config.read_text())["curva_cpu"], curva)
        self.pedir({"cambios": {"modo": "maximo"}})
        self.parar()
        self.assertEqual(self.pwm(), "2")

    def test_nunca_manda_cero(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "manual", "curva_cpu": [25] * 6, "curva_gpu": [25] * 6}})
        self.pedir({"cambios": {"modo": "auto"}})
        self.assertEqual(self.modulo.read_text(), "14 14")

    def test_reenvia_al_cambiar_la_energia(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "auto"}})
        self.pedir({"cambios": {"modo": "manual"}})
        self.modulo.write_text("0 0")
        self.perfil.write_text("performance")
        time.sleep(2.5)
        self.assertNotEqual(self.modulo.read_text(), "0 0")

    def test_critica_y_sensor_perdido(self):
        self.crear_modulo()
        self.temperatura.write_text("95000")
        time.sleep(2.5)
        self.assertEqual((self.modulo.read_text(), self.pedir({})["aplicado"]), ("55 57", "maximo"))
        self.temperatura.unlink()
        time.sleep(2.5)
        self.assertEqual((self.pwm(), self.pedir({})["aplicado"]), ("2", "auto"))

    def test_turbo(self):
        self.assertFalse(self.pedir({})["turbo_disponible"])
        turbo = self.hp.parents[3] / "system/cpu/cpufreq/boost"
        turbo.parent.mkdir(parents=True)
        turbo.write_text("1")
        self.assertTrue(self.pedir({"cambios": {"turbo": False}})["turbo_disponible"])
        self.assertEqual(turbo.read_text(), "0")
        turbo.write_text("1")  # Otro programa lo reactiva.
        time.sleep(2.5)
        self.assertEqual(turbo.read_text(), "0")
        self.pedir({"cambios": {"turbo": True}})
        self.assertEqual(turbo.read_text(), "1")
        self.assertFalse(self.pedir({"cambios": {"turbo": 1}})["ok"])

    def test_tope(self):
        self.assertEqual(self.tope.read_text(), "95")  # De serie no se toca.
        estado = self.pedir({"cambios": {"tope": 80}})
        self.assertEqual((self.tope.read_text(), estado["tope_correcto"]), ("80", True))
        self.assertEqual(json.loads(self.config.read_text())["tope"], 80)
        self.tope.write_text("100")  # El firmware lo cambia con el modo de energía.
        self.perfil.write_text("performance")
        time.sleep(2.5)
        self.assertEqual(self.tope.read_text(), "80")
        self.pedir({"cambios": {"tope": None}})
        self.assertEqual(self.tope.read_text(), "95")

    def test_tope_que_falla(self):
        self.ryzenadj.write_text("#!/bin/sh\nexit 1\n")
        self.assertFalse(self.pedir({"cambios": {"tope": 80}})["tope_correcto"])
        self.assertTrue(self.pedir({})["ok"])

    def test_grafica_con_driver_libre(self):
        gpu = self.hp.parents[4] / "bus/pci/drivers/nouveau/0000:01:00.0"
        (gpu / "power").mkdir(parents=True)
        (gpu / "hwmon/hwmon9").mkdir(parents=True)
        (gpu / "class").write_text("0x030000")
        sensor, estado = gpu / "hwmon/hwmon9/temp1_input", gpu / "power/runtime_status"
        sensor.write_text("62000")
        estado.write_text("active")
        time.sleep(2.5)
        self.assertEqual(self.pedir({})["gpu"], 62)
        sensor.write_text("45000")
        time.sleep(2.5)
        self.assertEqual(self.pedir({})["gpu"], 45)
        sensor.write_text("50000")  # En frío no se vuelve a leer hasta pasados 12 s.
        time.sleep(2.5)
        self.assertEqual(self.pedir({})["gpu"], 45)
        estado.write_text("suspended")
        time.sleep(2.5)
        self.assertIsNone(self.pedir({})["gpu"])

    def test_parado_en_frio_sube_el_minimo(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "manual", "curva_cpu": [25] * 6, "curva_gpu": [25] * 6}})
        (self.hp / "fan1_input").write_text("0")
        time.sleep(7)
        self.assertEqual((self.modulo.read_text(), self.pwm()), ("19 20", "2"))

    def test_parado_en_caliente_va_al_maximo(self):
        self.crear_modulo()
        for modo in ("auto", "manual"):
            self.pedir({"cambios": {"modo": modo}})
            (self.hp / "fan2_input").write_text("0")
            self.temperatura.write_text("75000")
            time.sleep(7)
            self.assertEqual(self.pedir({})["aplicado"], "maximo", modo)

    def test_parado_en_auto_y_frio_es_normal(self):
        self.pedir({"cambios": {"modo": "auto"}})
        (self.hp / "fan1_input").write_text("0")
        time.sleep(7)
        self.assertEqual(self.pwm(), "2")

    def test_el_maximo_se_repite(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "maximo"}})
        self.modulo.write_text("0 0")  # El firmware lo suelta.
        time.sleep(servicio.REENVIO + 3)
        self.assertEqual(self.modulo.read_text(), "55 57")

    def test_maximo_parado_prueba_la_otra_via(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "maximo"}})
        (self.hp / "fan1_input").write_text("0")
        time.sleep(7)
        self.assertEqual(self.pwm(), "0")

    def test_maximo_sin_modulo(self):
        self.pedir({"cambios": {"modo": "maximo"}})
        self.assertEqual(self.pwm(), "0")

    def test_auto_parado_en_templado_usa_la_curva_de_serie(self):
        self.crear_modulo()
        self.pedir({"cambios": {"modo": "auto"}})
        (self.hp / "fan1_input").write_text("0")
        self.temperatura.write_text("64000")
        time.sleep(8)
        self.assertIsInstance(self.pedir({})["aplicado"], list)
        (self.hp / "fan1_input").write_text("2500")
        self.temperatura.write_text("45000")
        time.sleep(3)
        self.assertEqual(self.pedir({})["aplicado"], "auto")

    def test_sin_modulo_alterna(self):
        self.assertFalse(self.pedir({})["modulo"])
        self.assertEqual(self.pwm(), "2")
        self.assertEqual(self.pedir({"cambios": {"curva_cpu": [90] * 6}})["aplicado"], "maximo")
        self.assertEqual(self.pwm(), "0")

    def test_peticiones_malas_no_lo_tumban(self):
        for mala in (b"basura\n", b"[]\n", b"\n", b"\xff\n", {"cambios": {"otra": 1}},
                     {"cambios": 3}, {"cambios": {"curva_cpu": [0] * 6}}, {"cambios": {"modo": []}}):
            self.assertFalse(self.pedir(mala)["ok"], mala)
        self.assertTrue(self.pedir({})["ok"])


if __name__ == "__main__":
    unittest.main()
