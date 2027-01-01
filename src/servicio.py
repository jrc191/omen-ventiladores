#!/usr/bin/python3
"""Servicio de ventiladores para HP Omen: decide el modo y lo aplica en hp-wmi."""

import glob
import grp
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

SYS = os.environ.get("OMEN_SYS", "/sys")
RUTA_SOCKET = os.environ.get("OMEN_SOCKET", "/run/omen-ventiladores/control.sock")
RUTA_CONFIG = os.environ.get("OMEN_CONFIG", "/var/lib/omen-ventiladores/config.json")
RUTA_TOPE_SERIE = os.path.join(os.path.dirname(RUTA_CONFIG), "tope-serie.json")
GRUPO = "wheel"

INTERVALO = 2
REENVIO = 15  # El firmware suelta el manual y el máximo a los 120 s sin órdenes.
PWM_MAXIMO, PWM_AUTO = "0", "2"
MODOS = ("auto", "manual", "maximo")

TEMPERATURAS = (40, 50, 60, 70, 80, 90)
VELOCIDAD_MINIMA = 25  # Porcentaje. Por debajo podrían pararse.
RPM_MAXIMAS = (55, 57)  # Centenares de rpm de cada ventilador.
CRITICA_CPU, CRITICA_GPU = 92, 85  # A partir de aquí, al máximo diga lo que diga la curva.
SUBE_SIN_MODULO, BAJA_SIN_MODULO = 80, 55
RPM_PARADO, CICLOS_PARADO = 500, 3  # Por debajo de esas rpm durante 3 ciclos, está parado.
FRIO, TEMPLADO, CALIENTE = 50, 60, 70
SEGUNDOS_RESCATE = 60
# Cada lectura del sensor de nouveau mantiene la gráfica despierta unos 5 s.
NOUVEAU_TEMPLADA, NOUVEAU_ESPERA = 60, 12
SUBIDA_SUELO, SUELO_MAXIMO = 10, 60
TOPES = (75, 80, 85, 88)  # Por debajo de CRITICA_CPU, para no forzar el máximo a cada pico.
REENVIO_TOPE = 30  # El firmware puede cambiarlo al suspender o cambiar de modo de energía.

POR_DEFECTO = {
    "modo": "auto",
    "turbo": True,
    "tope": None,
    "curva_cpu": [30, 35, 45, 60, 80, 100],
    "curva_gpu": [30, 35, 45, 65, 90, 100],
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
    if type(config.get("turbo")) is not bool:
        raise ValueError("El turbo solo puede estar activado o desactivado")
    tope = config.get("tope")
    if tope is not None and (type(tope) is not int or tope not in TOPES):
        raise ValueError("Temperatura máxima no válida")
    for clave in ("curva_cpu", "curva_gpu"):
        curva = config.get(clave)
        if not isinstance(curva, list) or len(curva) != len(TEMPERATURAS):
            raise ValueError(f"La curva necesita {len(TEMPERATURAS)} puntos")
        if any(type(v) is not int or not VELOCIDAD_MINIMA <= v <= 100 for v in curva):
            raise ValueError(f"La velocidad va de {VELOCIDAD_MINIMA} a 100 %")
        if curva != sorted(curva):
            raise ValueError("La curva no puede bajar al subir la temperatura")
    return {clave: config[clave] for clave in POR_DEFECTO}


def cargar_config():
    try:
        with open(RUTA_CONFIG, encoding="utf-8") as f:
            guardada = json.load(f)
        if guardada.get("modo") == "inteligente":  # Versión anterior.
            guardada["modo"] = "manual"
        config = validar({**POR_DEFECTO, **guardada})
    except (OSError, ValueError, TypeError, AttributeError):
        config = dict(POR_DEFECTO)
    # El máximo es una elección puntual: no sobrevive a un reinicio.
    if config["modo"] == "maximo":
        config["modo"] = "auto"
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


def rutas_turbo():
    general = f"{SYS}/devices/system/cpu/cpufreq/boost"
    if os.path.exists(general):
        return [general]
    return glob.glob(f"{SYS}/devices/system/cpu/cpufreq/policy*/boost")


def escribir_turbo(activo):
    valor = "1" if activo else "0"
    for ruta in rutas_turbo():
        if leer(ruta) == valor:
            continue
        try:
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(valor)
        except OSError as error:
            print(f"No se pudo cambiar el turbo: {error}", flush=True)


def ryzenadj(*argumentos):
    """Devuelve la salida de RyzenAdj o None si no está o falla."""
    programa = shutil.which("ryzenadj")
    if programa is None:
        return None
    try:
        return subprocess.run([programa, *argumentos], capture_output=True, text=True,
                              timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def leer_tope():
    encontrado = re.search(r"THM LIMIT CORE\s*\|\s*(\d+)", ryzenadj("--info") or "")
    return int(encontrado.group(1)) if encontrado else None


def escribir_tope(grados):
    return "Successfully set tctl_temp" in (ryzenadj(f"--tctl-temp={grados}") or "")


def tope_de_serie():
    """Límite de fábrica. Se anota una vez por arranque, antes de cambiar nada."""
    arranque = leer("/proc/sys/kernel/random/boot_id")
    try:
        with open(RUTA_TOPE_SERIE, encoding="utf-8") as f:
            guardado = json.load(f)
        if guardado["arranque"] == arranque:
            return guardado["grados"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    grados = leer_tope()
    if grados is not None:
        try:
            with open(RUTA_TOPE_SERIE, "w", encoding="utf-8") as f:
                json.dump({"arranque": arranque, "grados": grados}, f)
        except OSError as error:
            print(f"No se pudo anotar el límite de serie: {error}", flush=True)
    return grados


def ruta_objetivo():
    ruta = f"{SYS}/devices/platform/omen_ventiladores/objetivo"
    return ruta if os.path.exists(ruta) else None


def escribir_objetivo(porcentajes):
    """Fija la velocidad de cada ventilador. Necesita el módulo omen_ventiladores."""
    valores = [round(maximo * p / 100) for maximo, p in zip(RPM_MAXIMAS, porcentajes)]
    try:
        with open(ruta_objetivo() or "", "w", encoding="utf-8") as f:
            f.write(f"{valores[0]} {valores[1]}")
        return True
    except OSError as error:
        print(f"No se pudo fijar la velocidad: {error}", flush=True)
        return False


def volver_a_auto():
    """Devuelve el control a la BIOS.

    Nunca se manda velocidad 0: dejaría los ventiladores parados hasta que
    venciera el temporizador del firmware. Reescribir el perfil térmico hace
    que la BIOS retome su propia curva.
    """
    correcto = escribir_pwm(PWM_AUTO)
    ruta = f"{SYS}/firmware/acpi/platform_profile"
    perfil = leer(ruta)
    if perfil and perfil != "custom" and ruta_objetivo():
        try:
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(perfil)
        except OSError:
            pass
    return correcto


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


def graficas_despiertas(driver):
    """Carpetas de las gráficas de ese driver que ya están despiertas."""
    for carpeta in glob.glob(f"{SYS}/bus/pci/drivers/{driver}/0000:*"):
        if not (leer(f"{carpeta}/class") or "").startswith("0x03"):
            continue
        if leer(f"{carpeta}/power/runtime_status") == "active":
            yield carpeta


ultima_nouveau = {}  # carpeta: (cuándo se leyó, grados)


def temperatura_nouveau(carpeta):
    """Lee el sensor de nouveau. En frío espacia las lecturas: cada una retrasa el reposo."""
    cuando, grados = ultima_nouveau.get(carpeta, (0.0, None))
    ahora = time.monotonic()
    if grados is not None and grados < NOUVEAU_TEMPLADA and ahora - cuando < NOUVEAU_ESPERA:
        return grados
    grados = None
    for ruta in glob.glob(f"{carpeta}/hwmon/hwmon*/temp1_input"):
        valor = leer(ruta)
        if valor and valor.isdigit():
            grados = int(valor) // 1000
    ultima_nouveau[carpeta] = (ahora, grados)
    return grados


def temperatura_gpu():
    """None si la gráfica duerme: consultarla la despertaría y gastaría batería."""
    for carpeta in graficas_despiertas("nvidia"):
        try:
            salida = subprocess.run(
                ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        encontrado = re.match(r"\d+", salida.strip())
        return int(encontrado.group()) if encontrado else None
    for carpeta in graficas_despiertas("nouveau"):
        return temperatura_nouveau(carpeta)
    ultima_nouveau.clear()
    return None


def velocidad(curva, temperatura):
    """Interpola la curva y devuelve un porcentaje."""
    if temperatura is None or temperatura <= TEMPERATURAS[0]:
        return curva[0]
    for i in range(1, len(TEMPERATURAS)):
        t0, t1 = TEMPERATURAS[i - 1], TEMPERATURAS[i]
        if temperatura <= t1:
            return round(curva[i - 1] + (curva[i] - curva[i - 1]) * (temperatura - t0) / (t1 - t0))
    return curva[-1]


def suavizar(anterior, actual):
    """Evita acelerones por picos: sube a medias y baja 1 °C por ciclo."""
    if actual is None or anterior is None:
        return actual
    if actual > anterior:
        return (anterior + actual) / 2 if actual - anterior > 1 else actual
    return max(actual, anterior - 1)


def decidir(config, cpu, gpu, suave_cpu, suave_gpu):
    """Devuelve "auto", "maximo" o los porcentajes de los dos ventiladores."""
    if config["modo"] != "manual":
        return config["modo"]
    if cpu is None:
        return "auto"  # Sin temperatura no se decide nada: manda la BIOS.
    if cpu >= CRITICA_CPU or (gpu or 0) >= CRITICA_GPU:
        return "maximo"
    return (velocidad(config["curva_cpu"], suave_cpu), velocidad(config["curva_gpu"], suave_gpu))


class Servicio:
    def __init__(self):
        self.config = cargar_config()
        self.aplicado = None
        self.enviado = 0.0
        self.cpu = self.gpu = None
        self.suave_cpu = self.suave_gpu = None
        self.perfil = None
        self.rpm = [None, None]
        self.parado = 0
        self.suelo = VELOCIDAD_MINIMA
        self.rescate_hasta = 0.0
        self.respaldo = False
        self.maximo_por_driver = False
        self.via = None
        self.tope_serie = tope_de_serie()
        self.tope_enviado = float("-inf")
        self.tope_correcto = True
        self.dormido = self.tiempo_dormido()

    @staticmethod
    def tiempo_dormido():
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

    def medir(self):
        self.cpu, self.gpu = temperatura_cpu(), temperatura_gpu()
        self.suave_cpu = suavizar(self.suave_cpu, self.cpu)
        self.suave_gpu = suavizar(self.suave_gpu, self.gpu)
        self.rpm = leer_rpm()
        hay_parado = any(v is not None and v < RPM_PARADO for v in self.rpm)
        self.parado = self.parado + 1 if hay_parado else 0

    def comprobar_cambios_externos(self):
        """Suspender o cambiar el modo de energía puede deshacer lo aplicado."""
        dormido = self.tiempo_dormido()
        perfil = leer(f"{SYS}/firmware/acpi/platform_profile")
        if dormido - self.dormido > 1 or perfil != self.perfil:
            self.enviado = self.tope_enviado = float("-inf")
        self.dormido, self.perfil = dormido, perfil

    def aplicar_tope(self):
        """Repite el límite elegido. Sin límite, no se toca el de la BIOS."""
        tope, ahora = self.config["tope"], time.monotonic()
        if tope is None or ahora - self.tope_enviado < REENVIO_TOPE:
            return
        correcto = escribir_tope(tope)
        if self.tope_correcto and not correcto:
            print(f"No se pudo limitar la CPU a {tope} °C", flush=True)
        self.tope_correcto, self.tope_enviado = correcto, ahora

    def quitar_tope(self):
        self.tope_correcto = self.tope_serie is not None and escribir_tope(self.tope_serie)

    def sin_modulo(self, decision):
        """Sin velocidades intermedias, la curva solo elige entre automático y máximo."""
        limite = BAJA_SIN_MODULO if self.aplicado == "maximo" else SUBE_SIN_MODULO
        return "maximo" if max(decision) >= limite else "auto"

    def proteger(self, decision, ahora):
        """Reacciona si un ventilador se para cuando no debería.

        En manual sube la velocidad mínima, por si el firmware no admite una tan
        baja. Al máximo prueba la otra forma de pedirlo. En automático es normal
        que se paren en frío; si pasa en templado, la BIOS no está respondiendo
        y se usa la curva de serie hasta que se enfríe.
        """
        temperatura = max(self.cpu or 0, self.gpu or 0)
        if temperatura < FRIO or self.config["modo"] != "auto":
            self.respaldo = False
        if self.parado >= CICLOS_PARADO and (decision != "auto" or temperatura >= TEMPLADO):
            print(f"AVISO: ventilador parado. rpm {self.rpm}, CPU {self.cpu} °C, "
                  f"GPU {self.gpu} °C, pedido {self.aplicado} por {self.via}", flush=True)
            self.parado = 0
            self.enviado = float("-inf")
            if self.aplicado == "maximo":
                self.maximo_por_driver = not self.maximo_por_driver
            elif isinstance(decision, tuple):
                self.suelo = min(self.suelo + SUBIDA_SUELO, SUELO_MAXIMO)
            if decision == "auto" and ruta_objetivo():
                self.respaldo = True
            if temperatura >= CALIENTE:
                self.rescate_hasta = ahora + SEGUNDOS_RESCATE
        if ahora < self.rescate_hasta:
            return "maximo"
        if decision == "auto" and self.respaldo:
            decision = (velocidad(POR_DEFECTO["curva_cpu"], self.suave_cpu),
                        velocidad(POR_DEFECTO["curva_gpu"], self.suave_gpu))
        if isinstance(decision, tuple):
            return tuple(max(v, self.suelo) for v in decision)
        return decision

    def enviar(self, decision):
        """Manda la orden al driver. Devuelve si ha funcionado."""
        if decision == "auto":
            self.via = "bios"
            return volver_a_auto()
        maximo = decision == "maximo"
        if ruta_objetivo() and not (maximo and self.maximo_por_driver):
            # Antes hay que avisar a hp-wmi, o volvería a poner su máximo cada 90 s.
            if self.via != "modulo":
                escribir_pwm(PWM_AUTO)
            self.via = "modulo"
            if escribir_objetivo((100, 100) if maximo else decision):
                return True
        if not maximo:
            return False
        self.via = "driver"
        return escribir_pwm(PWM_MAXIMO)

    def aplicar(self):
        self.comprobar_cambios_externos()
        self.aplicar_tope()
        # Activado no se impone: el modo Eco del sistema puede quitarlo por su cuenta.
        if not self.config["turbo"]:
            escribir_turbo(False)
        decision = decidir(self.config, self.cpu, self.gpu, self.suave_cpu, self.suave_gpu)
        if isinstance(decision, tuple) and ruta_objetivo() is None:
            decision = self.sin_modulo(decision)

        ahora = time.monotonic()
        decision = self.proteger(decision, ahora)
        antes = self.aplicado
        # Todo se repite para que el firmware no lo suelte, salvo devolverle el control.
        caduca = float("inf") if decision == "auto" else REENVIO
        if decision == antes and ahora - self.enviado < caduca:
            return
        correcto = self.enviar(decision)
        if correcto:
            self.aplicado, self.enviado = decision, ahora
            if type(decision) is not type(antes) or (decision != antes and decision in MODOS):
                nombre = decision if isinstance(decision, str) else "curva manual"
                print(f"CPU {self.cpu} °C, GPU {self.gpu} °C: {nombre}", flush=True)
        elif isinstance(decision, tuple):
            volver_a_auto()
            self.aplicado = None

    def estado(self):
        return {
            "ok": True,
            "config": self.config,
            "temperaturas": TEMPERATURAS,
            "velocidad_minima": VELOCIDAD_MINIMA,
            "cpu": self.cpu,
            "gpu": self.gpu,
            "rpm": self.rpm,
            "aplicado": self.aplicado,
            "compatible": carpeta_hp() is not None,
            "turbo_disponible": bool(rutas_turbo()),
            "topes": TOPES,
            "tope_disponible": shutil.which("ryzenadj") is not None,
            "tope_correcto": self.tope_correcto,
            "modulo": ruta_objetivo() is not None,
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
                self.aplicado = None  # El modo nuevo decide desde cero, sin esperas.
            if nueva["tope"] != self.config["tope"]:
                self.tope_enviado = float("-inf")
                if nueva["tope"] is None:
                    self.quitar_tope()
            encender = nueva["turbo"] and not self.config["turbo"]
            self.config = nueva
            self.aplicar_tope()  # Antes que el turbo, para no subir sin límite.
            if encender:
                escribir_turbo(True)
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
        sys.exit(0 if volver_a_auto() else 1)

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        Servicio().ejecutar(abrir_socket())
    except KeyboardInterrupt:
        pass
    finally:
        volver_a_auto()


if __name__ == "__main__":
    main()
