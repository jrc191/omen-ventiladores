#!/usr/bin/python3
"""Servicio de ventiladores para HP Omen: decide el modo y lo aplica en hp-wmi."""

import glob
import grp
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

SYS = os.environ.get("OMEN_SYS", "/sys")
RUTA_SOCKET = os.environ.get("OMEN_SOCKET", "/run/omen-ventiladores/control.sock")
RUTA_CONFIG = os.environ.get("OMEN_CONFIG", "/var/lib/omen-ventiladores/config.json")
GRUPO = "wheel"

INTERVALO = 3
PWM_MAXIMO, PWM_AUTO = "0", "2"
MODOS = ("auto", "inteligente", "maximo")
LIMITES = {
    "sube_cpu": (60, 95),
    "baja_cpu": (40, 90),
    "sube_gpu": (55, 87),
    "baja_gpu": (40, 82),
    "minimo": (10, 300),
}
POR_DEFECTO = {
    "modo": "inteligente",
    "sube_cpu": 85,
    "baja_cpu": 70,
    "sube_gpu": 78,
    "baja_gpu": 65,
    "minimo": 45,
}


def leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def validar(config):
    """Devuelve una configuración completa y correcta o lanza ValueError."""
    if config.get("modo") not in MODOS:
        raise ValueError("Modo desconocido")
    for clave, (minimo, maximo) in LIMITES.items():
        valor = config.get(clave)
        if type(valor) is not int or not minimo <= valor <= maximo:
            raise ValueError(f"{clave} debe estar entre {minimo} y {maximo}")
    for chip in ("cpu", "gpu"):
        if config[f"sube_{chip}"] - config[f"baja_{chip}"] < 5:
            raise ValueError("Tiene que haber al menos 5 °C entre subir y bajar")
    return {clave: config[clave] for clave in POR_DEFECTO}


def cargar_config():
    try:
        with open(RUTA_CONFIG, encoding="utf-8") as f:
            config = validar({**POR_DEFECTO, **json.load(f)})
    except (OSError, ValueError, TypeError):
        config = dict(POR_DEFECTO)
    # El máximo es una elección puntual: no sobrevive a un reinicio.
    if config["modo"] == "maximo":
        config["modo"] = "inteligente"
    return config


def guardar_config(config):
    temporal = RUTA_CONFIG + ".tmp"
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    os.replace(temporal, RUTA_CONFIG)


def carpeta_hp():
    rutas = glob.glob(f"{SYS}/devices/platform/hp-wmi/hwmon/hwmon*/pwm1_enable")
    return os.path.dirname(rutas[0]) if rutas else None


def escribir_pwm(valor):
    carpeta = carpeta_hp()
    if carpeta is None:
        return False
    try:
        with open(f"{carpeta}/pwm1_enable", "w", encoding="utf-8") as f:
            f.write(valor)
        return True
    except OSError as error:
        print(f"No se pudo escribir en pwm1_enable: {error}", flush=True)
        return False


def leer_rpm():
    carpeta = carpeta_hp()
    valores = [leer(f"{carpeta}/fan{n}_input") for n in (1, 2)] if carpeta else [None, None]
    return [int(v) if v and v.isdigit() else None for v in valores]


def temperatura_cpu():
    for carpeta in glob.glob(f"{SYS}/class/hwmon/hwmon*"):
        if leer(f"{carpeta}/name") == "k10temp":
            valor = leer(f"{carpeta}/temp1_input")
            if valor and valor.isdigit():
                return int(valor) // 1000
    return None


def temperatura_gpu():
    """None si la gráfica duerme: consultarla la despertaría y gastaría batería."""
    for carpeta in glob.glob(f"{SYS}/bus/pci/drivers/nvidia/0000:*"):
        if not (leer(f"{carpeta}/class") or "").startswith("0x03"):
            continue
        if leer(f"{carpeta}/power/runtime_status") != "active":
            continue
        try:
            salida = subprocess.run(
                ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        encontrado = re.match(r"\d+", salida.strip())
        return int(encontrado.group()) if encontrado else None
    return None


def decidir(config, cpu, gpu, al_maximo, segundos_al_maximo):
    """Decide si los ventiladores deben ir al máximo."""
    if config["modo"] == "maximo":
        return True
    if config["modo"] == "auto" or cpu is None:
        return False
    gpu = gpu if gpu is not None else 0
    if not al_maximo:
        return cpu >= config["sube_cpu"] or gpu >= config["sube_gpu"]
    frio = cpu <= config["baja_cpu"] and gpu <= config["baja_gpu"]
    return not (frio and segundos_al_maximo >= config["minimo"])


class Servicio:
    def __init__(self):
        self.config = cargar_config()
        self.al_maximo = None
        self.desde = 0.0
        self.cpu = self.gpu = None
        self.dormido = self.tiempo_dormido()

    @staticmethod
    def tiempo_dormido():
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

    def medir(self):
        self.cpu, self.gpu = temperatura_cpu(), temperatura_gpu()

    def aplicar(self):
        dormido = self.tiempo_dormido()
        if dormido - self.dormido > 1:
            self.al_maximo = None  # Tras suspender, el firmware puede haberlo cambiado.
        self.dormido = dormido

        segundos = time.monotonic() - self.desde
        maximo = decidir(self.config, self.cpu, self.gpu, bool(self.al_maximo), segundos)
        if maximo == self.al_maximo:
            return
        if escribir_pwm(PWM_MAXIMO if maximo else PWM_AUTO):
            self.al_maximo, self.desde = maximo, time.monotonic()
            print(f"CPU {self.cpu} °C, GPU {self.gpu} °C: "
                  f"{'máximo' if maximo else 'automático'}", flush=True)

    def estado(self):
        return {
            "ok": True,
            "config": self.config,
            "limites": LIMITES,
            "cpu": self.cpu,
            "gpu": self.gpu,
            "rpm": leer_rpm(),
            "al_maximo": bool(self.al_maximo),
            "compatible": carpeta_hp() is not None,
        }

    def responder(self, peticion):
        if not isinstance(peticion, dict):
            raise ValueError("Petición no válida")
        cambios = peticion.get("cambios")
        if cambios is not None:
            if not isinstance(cambios, dict) or not set(cambios) <= set(POR_DEFECTO):
                raise ValueError("Cambios no válidos")
            nueva = validar({**self.config, **cambios})
            guardar_config(nueva)
            if nueva["modo"] != self.config["modo"]:
                self.al_maximo = None  # El modo nuevo decide desde cero, sin esperas.
            self.config = nueva
            self.aplicar()
        return self.estado()

    def atender(self, conexion):
        with conexion:
            conexion.settimeout(1)
            try:
                with conexion.makefile("rb") as entrada:
                    linea = entrada.readline(4096)
                try:
                    respuesta = self.responder(json.loads(linea))
                except (ValueError, OSError) as error:
                    respuesta = {"ok": False, "error": str(error)}
                conexion.sendall(json.dumps(respuesta).encode() + b"\n")
            except OSError:
                pass

    def ejecutar(self, servidor):
        proxima = 0.0
        while True:
            espera = proxima - time.monotonic()
            if espera <= 0:
                self.medir()
                self.aplicar()
                proxima = time.monotonic() + INTERVALO
                continue
            servidor.settimeout(espera)
            try:
                conexion, _ = servidor.accept()
            except TimeoutError:
                continue
            self.atender(conexion)


def abrir_socket():
    if os.path.exists(RUTA_SOCKET):
        os.unlink(RUTA_SOCKET)
    servidor = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    anterior = os.umask(0o177)
    servidor.bind(RUTA_SOCKET)
    os.umask(anterior)
    if os.geteuid() == 0:
        try:
            os.chown(RUTA_SOCKET, 0, grp.getgrnam(GRUPO).gr_gid)
            os.chmod(RUTA_SOCKET, 0o660)
        except KeyError:
            print(f"No existe el grupo {GRUPO}: solo root podrá usar la app", flush=True)
    servidor.listen(8)
    return servidor


def main():
    if sys.argv[1:] == ["--auto"]:
        sys.exit(0 if escribir_pwm(PWM_AUTO) else 1)

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        Servicio().ejecutar(abrir_socket())
    except KeyboardInterrupt:
        pass
    finally:
        escribir_pwm(PWM_AUTO)


if __name__ == "__main__":
    main()
