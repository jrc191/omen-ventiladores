#!/usr/bin/python3
"""Ventana de rendimiento: modo de energía y ventiladores del HP Omen."""

import json
import os
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from cristal import Difuminado, Fondo, Medidor, Segmentado  # noqa: E402
from curva import Curva  # noqa: E402

ID_APP = "io.github.jrc191.OmenVentiladores"
RUTA_SOCKET = os.environ.get("OMEN_SOCKET", "/run/omen-ventiladores/control.sock")
CARPETA = Path(__file__).resolve().parent
URL_VERSION = os.environ.get(
    "OMEN_URL_VERSION", "https://raw.githubusercontent.com/jrc191/omen-ventiladores/main/VERSION")

RUTA_AJUSTES = Path(GLib.get_user_config_dir()) / "omen-ventiladores" / "app.json"

ESTILOS = (
    ("cristal", "Cristal", "Vidrio y luces según la temperatura"),
    ("omen", "Omen", "Negro y rojo"),
)
ENERGIA = (
    ("power-saver", "Eco", "Menos consumo y ruido"),
    ("balanced", "Equilibrado", "Para el día a día"),
    ("performance", "Rendimiento", "Toda la potencia"),
)
VENTILADORES = (
    ("auto", "Auto", "Los controla la BIOS"),
    ("manual", "Manual", "Sigue tu curva"),
    ("maximo", "Máximo", "Siempre a tope"),
)
TOPES = (
    ("75", "75 °C", "Más fresco"),
    ("80", "80 °C", "Intermedio"),
    ("85", "85 °C", "Más potencia"),
    ("88", "88 °C", "Casi toda la potencia"),
    ("serie", "De serie", "El límite de la BIOS"),
)
PREAJUSTES = (
    ("Silencioso", [25, 25, 35, 50, 70, 100]),
    ("Equilibrado", [30, 35, 45, 60, 80, 100]),
    ("Agresivo", [40, 50, 65, 80, 100, 100]),
)


def pedir(peticion):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conexion:
        conexion.settimeout(8)
        conexion.connect(RUTA_SOCKET)
        conexion.sendall(json.dumps(peticion).encode() + b"\n")
        with conexion.makefile("rb") as entrada:
            return json.loads(entrada.readline())


def cargar_estilo():
    try:
        estilo = json.loads(RUTA_AJUSTES.read_text(encoding="utf-8"))["estilo"]
    except (OSError, ValueError, KeyError, TypeError):
        estilo = None
    return estilo if estilo in [clave for clave, *_ in ESTILOS] else ESTILOS[0][0]


def guardar_estilo(estilo):
    try:
        RUTA_AJUSTES.parent.mkdir(parents=True, exist_ok=True)
        RUTA_AJUSTES.write_text(json.dumps({"estilo": estilo}), encoding="utf-8")
    except OSError as error:
        print(f"No se pudo guardar el estilo: {error}", file=sys.stderr)


def version_instalada():
    try:
        return (CARPETA / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def version_publicada():
    with urllib.request.urlopen(URL_VERSION, timeout=10) as respuesta:
        return respuesta.read(32).decode("ascii").strip()


def numeros(version):
    return tuple(int(n) for n in version.split("."))


def etiqueta(texto, clase, **kwargs):
    return Gtk.Label(label=texto, xalign=0, css_classes=[clase], **kwargs)


class Lectura(Gtk.Box):
    def __init__(self, nombre, es_temperatura):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                         css_classes=["lectura"])
        self.unidad = "°C" if es_temperatura else "rpm"
        self.valor = etiqueta("–", "valor")
        self.append(etiqueta(nombre, "nombre"))
        self.append(self.valor)

    def poner(self, numero, vacio="–"):
        self.valor.set_label(vacio if numero is None else f"{numero} {self.unidad}")


class Opciones(Gtk.Box):
    """Fila de tarjetas de las que solo se puede elegir una."""

    def __init__(self, opciones, al_elegir):
        super().__init__(spacing=12, homogeneous=True)
        self.botones = {}
        self.al_elegir = al_elegir
        self.silencio = False
        for clave, titulo, detalle in opciones:
            caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            caja.append(etiqueta(titulo, "titulo"))
            caja.append(etiqueta(detalle, "detalle", wrap=True))
            boton = Gtk.ToggleButton(child=caja, css_classes=["opcion"])
            if self.botones:
                boton.set_group(next(iter(self.botones.values())))
            boton.connect("toggled", self.al_pulsar, clave)
            self.append(boton)
            self.botones[clave] = boton

    def al_pulsar(self, boton, clave):
        if boton.get_active() and not self.silencio:
            self.al_elegir(clave)

    def marcar(self, clave):
        if clave in self.botones:
            self.silencio = True
            self.botones[clave].set_active(True)
            self.silencio = False


class Energia:
    """Modo de energía del sistema: el mismo que cambia el menú rápido de GNOME."""

    NOMBRE = "org.freedesktop.UPower.PowerProfiles"
    RUTA = "/org/freedesktop/UPower/PowerProfiles"

    def __init__(self, al_cambiar, al_fallar):
        self.al_cambiar, self.al_fallar = al_cambiar, al_fallar
        self.proxy = None
        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
            self.NOMBRE, self.RUTA, self.NOMBRE, None, self.al_conectar)

    def al_conectar(self, _origen, resultado):
        try:
            self.proxy = Gio.DBusProxy.new_for_bus_finish(resultado)
        except GLib.Error:
            self.al_cambiar(None)
            return
        self.proxy.connect("g-properties-changed", lambda *_: self.avisar())
        self.avisar()

    def avisar(self):
        activo = self.proxy.get_cached_property("ActiveProfile") if self.proxy else None
        self.al_cambiar(activo.unpack() if activo else None)

    def poner(self, perfil):
        if self.proxy is None:
            return
        valor = GLib.Variant("(ssv)", (self.NOMBRE, "ActiveProfile", GLib.Variant("s", perfil)))
        self.proxy.get_connection().call(
            self.NOMBRE, self.RUTA, "org.freedesktop.DBus.Properties", "Set", valor,
            None, Gio.DBusCallFlags.NONE, 10000, None, self.al_poner)

    def al_poner(self, conexion, resultado):
        try:
            conexion.call_finish(resultado)
        except GLib.Error:
            self.al_fallar("No se pudo cambiar el modo de energía")
            self.avisar()


class Actualizaciones(Gtk.Box):
    """Busca versiones nuevas en GitHub y las instala con permiso del usuario."""

    def __init__(self):
        super().__init__(spacing=12, css_classes=["panel"])
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                         valign=Gtk.Align.CENTER)
        textos.append(etiqueta(f"Versión {version_instalada()}", "titulo-fila"))
        self.detalle = etiqueta("", "nota", wrap=True)
        textos.append(self.detalle)
        self.append(textos)
        self.espera = Gtk.Spinner(valign=Gtk.Align.CENTER)
        self.append(self.espera)
        self.boton = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["preajuste"])
        self.boton.connect("clicked", lambda *_: self.accion())
        self.append(self.boton)
        self.buscar()

    def poner(self, detalle, boton, accion):
        self.detalle.set_label(detalle)
        self.boton.set_label(boton)
        self.accion = accion
        self.boton.set_sensitive(accion is not None)
        self.espera.set_spinning(accion is None)

    def en_segundo_plano(self, tarea, al_acabar):
        def trabajo():
            try:
                resultado = tarea()
            except (OSError, ValueError) as error:
                resultado = error
            GLib.idle_add(al_acabar, resultado)

        threading.Thread(target=trabajo, daemon=True).start()

    def buscar(self):
        self.poner("Buscando actualizaciones…", "Buscar", None)
        self.en_segundo_plano(self.hay_nueva, self.al_buscar)

    @staticmethod
    def hay_nueva():
        publicada = version_publicada()
        return publicada if numeros(publicada) > numeros(version_instalada()) else None

    def al_buscar(self, resultado):
        if isinstance(resultado, urllib.error.HTTPError) and resultado.code == 404:
            self.poner("No se puede leer el repositorio. ¿Sigue siendo privado?",
                       "Reintentar", self.buscar)
        elif isinstance(resultado, Exception):
            self.poner("No se pudo comprobar. Revisa la conexión", "Reintentar", self.buscar)
        elif resultado:
            self.poner(f"Hay una versión nueva: {resultado}", "Actualizar", self.actualizar)
        else:
            self.poner("Tienes la última versión", "Buscar", self.buscar)

    def actualizar(self):
        self.poner("Actualizando. Puede tardar unos minutos…", "Actualizar", None)
        self.en_segundo_plano(
            lambda: subprocess.run(["pkexec", "/usr/bin/bash", str(CARPETA / "actualizar.sh")],
                                   capture_output=True, text=True, check=False),
            self.al_actualizar)

    def al_actualizar(self, resultado):
        if isinstance(resultado, Exception):
            self.poner("No se pudo iniciar la actualización", "Reintentar", self.actualizar)
        elif resultado.returncode == 0:
            self.poner("Actualización instalada", "Reabrir la app", self.reabrir)
        elif resultado.returncode in (126, 127):
            self.poner("Actualización cancelada", "Actualizar", self.actualizar)
        else:
            print(resultado.stdout, resultado.stderr, file=sys.stderr)
            lineas = (resultado.stdout + resultado.stderr).strip().splitlines()
            self.poner(f"No se pudo actualizar: {lineas[-1] if lineas else 'error desconocido'}",
                       "Reintentar", self.actualizar)

    @staticmethod
    def reabrir():
        os.execv(sys.executable, [sys.executable, str(CARPETA / "app.py")])


class Ventana(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(title="Omen Ventiladores", default_width=860,
                         default_height=800, **kwargs)
        self.ocupado = False
        self.version = 0
        self.config = None
        self.chip = "cpu"
        self.temperaturas = {"cpu": None, "gpu": None}

        self.estado = None
        self.perfil = None
        self.estilo = self.get_application().estilo

        self.aviso = Adw.Banner()
        self.avisos = Adw.ToastOverlay()
        self.desplazable = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.difuminado = Difuminado(self.desplazable)
        self.avisos.set_child(self.difuminado)
        self.cabecera = Adw.HeaderBar()
        vista = Adw.ToolbarView()
        vista.add_top_bar(self.cabecera)
        vista.add_top_bar(self.aviso)
        vista.set_content(self.avisos)
        self.fondo = Fondo()
        capas = Gtk.Overlay(child=self.fondo)
        capas.add_overlay(vista)
        self.set_content(capas)

        self.actualizaciones = Actualizaciones()
        self.construir()

        self.energia = Energia(self.mostrar_energia, self.avisar)
        self.refrescar()
        self.temporizador = GLib.timeout_add_seconds(2, self.refrescar)
        self.connect("close-request", self.al_cerrar)

    @property
    def cristal(self):
        return self.estilo == "cristal"

    def construir(self):
        """Monta la página con las piezas del estilo elegido. Todos hacen lo mismo."""
        if self.actualizaciones.get_parent():
            self.actualizaciones.get_parent().remove(self.actualizaciones)
        self.fondo.set_visible(self.cristal)
        self.difuminado.activo = self.cristal
        self.cabecera.set_show_title(not self.cristal)

        pagina = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=8,
                         margin_bottom=24, margin_start=24, margin_end=24)

        def seccion(titulo, *piezas):
            pagina.append(etiqueta(titulo if self.cristal else titulo.upper(), "seccion",
                                   margin_top=12))
            for pieza in piezas:
                pagina.append(pieza)

        opciones = Segmentado if self.cristal else Opciones
        self.opciones_energia = opciones(ENERGIA, lambda perfil: self.energia.poner(perfil))
        self.opciones_ventilador = opciones(VENTILADORES, self.al_elegir_modo)
        self.panel = self.crear_panel()
        estilos = opciones(ESTILOS, self.al_elegir_estilo)
        estilos.marcar(self.estilo)

        if self.cristal:
            pagina.append(etiqueta("Rendimiento", "titulo-grande"))
        pagina.append(self.crear_lecturas())
        seccion("Modo de energía", self.opciones_energia, self.crear_turbo(),
                self.crear_tope(opciones))
        seccion("Ventiladores", self.opciones_ventilador, self.panel)
        seccion("Apariencia", estilos)
        seccion("Actualizaciones", self.actualizaciones)
        self.desplazable.set_child(pagina)

    def al_elegir_estilo(self, estilo):
        guardar_estilo(estilo)
        # Fuera de la señal del botón, que desaparece al montar la página de nuevo.
        GLib.idle_add(self.cambiar_estilo, estilo)

    def cambiar_estilo(self, estilo):
        self.estilo = estilo
        self.get_application().poner_estilo(estilo)
        self.construir()
        self.mostrar_energia(self.perfil)
        if self.estado:
            self.mostrar(self.estado)

    def crear_lecturas(self):
        fila = Gtk.Box(spacing=12, homogeneous=True,
                       css_classes=["panel"] if self.cristal else [])
        pieza = Medidor if self.cristal else Lectura
        self.lecturas = {}
        for clave, nombre in (("cpu", "CPU"), ("gpu", "Gráfica"),
                              ("fan1", "Ventilador CPU"), ("fan2", "Ventilador gráfica")):
            self.lecturas[clave] = pieza(nombre, clave in ("cpu", "gpu"))
            fila.append(self.lecturas[clave])
        return fila

    def crear_turbo(self):
        self.fila_turbo = Gtk.Box(spacing=12, css_classes=["panel"])
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        textos.append(etiqueta("Turbo de la CPU", "titulo-fila"))
        textos.append(etiqueta(
            "Desactívalo para bajar temperatura y ruido a cambio de algo de potencia",
            "nota", wrap=True))
        self.fila_turbo.append(textos)
        self.turbo = Gtk.Switch(valign=Gtk.Align.CENTER, active=True)
        self.turbo.update_property([Gtk.AccessibleProperty.LABEL], ["Turbo de la CPU"])
        self.poniendo_turbo = False
        self.turbo.connect("notify::active", self.al_cambiar_turbo)
        self.fila_turbo.append(self.turbo)
        return self.fila_turbo

    def al_cambiar_turbo(self, *_):
        if not self.poniendo_turbo:
            self.enviar({"cambios": {"turbo": self.turbo.get_active()}})

    def crear_tope(self, opciones):
        self.fila_tope = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                 css_classes=["panel"])
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        textos.append(etiqueta("Temperatura máxima de la CPU", "titulo-fila"))
        self.nota_tope = etiqueta("", "nota", wrap=True)
        textos.append(self.nota_tope)
        self.fila_tope.append(textos)
        self.opciones_tope = opciones(TOPES, self.al_elegir_tope)
        self.fila_tope.append(self.opciones_tope)
        return self.fila_tope

    def al_elegir_tope(self, clave):
        self.enviar({"cambios": {"tope": None if clave == "serie" else int(clave)}})

    def mostrar_tope(self, estado):
        tope = estado["config"]["tope"]
        self.fila_tope.set_sensitive(estado["tope_disponible"])
        self.opciones_tope.marcar("serie" if tope is None else str(tope))
        if not estado["tope_disponible"]:
            texto = "No disponible: falta RyzenAdj en el sistema"
        elif estado["tope_correcto"]:
            texto = "Al llegar a ella, el procesador baja de velocidad. Se recuerda al reiniciar"
        elif tope is None:
            texto = "El límite de la BIOS volverá al reiniciar"
        else:
            texto = "No se pudo aplicar. El procesador usa el límite anterior"
        self.nota_tope.set_label(texto)

    def crear_panel(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        css_classes=["panel"], visible=False)
        cabecera = Gtk.Box(spacing=6)
        primero = None
        for chip, nombre in (("cpu", "CPU"), ("gpu", "Gráfica")):
            boton = Gtk.ToggleButton(label=nombre, group=primero, active=chip == self.chip,
                                     css_classes=["pestana"])
            primero = primero or boton
            boton.connect("toggled", self.al_elegir_chip, chip)
            cabecera.append(boton)
        cabecera.append(Gtk.Box(hexpand=True))
        for nombre, valores in PREAJUSTES:
            boton = Gtk.Button(label=nombre, css_classes=["preajuste"])
            boton.connect("clicked", self.al_elegir_preajuste, valores)
            cabecera.append(boton)
        panel.append(cabecera)

        self.curva = Curva("#0a84ff", "#ffffff") if self.cristal else Curva("#ff3b4e", "#17171c")
        self.curva.connect("cambiada", self.al_cambiar_curva)
        panel.append(self.curva)
        self.nota = etiqueta("", "nota", wrap=True)
        panel.append(self.nota)
        return panel

    def al_cerrar(self, *_):
        GLib.source_remove(self.temporizador)
        return False

    def avisar(self, texto):
        self.avisos.add_toast(Adw.Toast(title=GLib.markup_escape_text(texto)))

    def al_elegir_modo(self, modo):
        self.panel.set_visible(modo == "manual")
        self.enviar({"cambios": {"modo": modo}})

    def al_elegir_chip(self, boton, chip):
        if boton.get_active() and self.config:
            self.chip = chip
            self.curva.poner(self.config[f"curva_{chip}"])
            self.curva.poner_actual(self.temperaturas[chip])

    def al_elegir_preajuste(self, _boton, valores):
        self.curva.poner(valores)
        self.al_cambiar_curva()

    def al_cambiar_curva(self, *_):
        if self.config:
            clave = f"curva_{self.chip}"
            self.config[clave] = list(self.curva.valores)
            self.enviar({"cambios": {clave: self.config[clave]}})

    def refrescar(self):
        if not self.ocupado:
            self.enviar({}, consulta=True)
        return GLib.SOURCE_CONTINUE

    def enviar(self, peticion, consulta=False):
        """Habla con el servicio en otro hilo para no congelar la ventana."""
        if consulta:
            self.ocupado = True
        else:
            self.version += 1
        version = self.version

        def trabajo():
            try:
                respuesta = pedir(peticion)
            except (OSError, ValueError) as error:
                respuesta = error
            GLib.idle_add(self.recibir, respuesta, version, consulta)

        # No es daemon: al cerrar la ventana, un cambio pendiente termina de enviarse.
        threading.Thread(target=trabajo).start()

    def recibir(self, respuesta, version, consulta):
        if consulta:
            self.ocupado = False
        if version != self.version:
            return  # Hay un cambio más reciente en camino.
        if isinstance(respuesta, Exception):
            self.sin_servicio(respuesta)
        elif not respuesta["ok"]:
            self.avisar(respuesta["error"])
            self.enviar({})
        else:
            self.mostrar(respuesta)

    def sin_servicio(self, error):
        if isinstance(error, PermissionError):
            texto = "Tu usuario no tiene permiso: tiene que ser administrador"
        else:
            texto = "El servicio no responde. Prueba a reiniciar el portátil"
        self.aviso.set_title(texto)
        self.aviso.set_revealed(True)
        self.opciones_ventilador.set_sensitive(False)
        self.fila_turbo.set_sensitive(False)
        self.fila_tope.set_sensitive(False)
        self.panel.set_sensitive(False)
        for lectura in self.lecturas.values():
            lectura.poner(None)

    def mostrar_energia(self, perfil):
        self.perfil = perfil
        self.opciones_energia.set_sensitive(perfil is not None)
        self.opciones_energia.marcar(perfil)

    def mostrar(self, estado):
        self.estado = estado
        self.aviso.set_title("Este equipo no permite controlar los ventiladores")
        self.aviso.set_revealed(not estado["compatible"])
        self.opciones_ventilador.set_sensitive(estado["compatible"])
        self.panel.set_sensitive(estado["compatible"])

        cpu, gpu = estado["cpu"], estado["gpu"]
        self.temperaturas = {"cpu": cpu, "gpu": gpu}
        self.lecturas["cpu"].poner(cpu)
        self.lecturas["gpu"].poner(gpu, "En reposo")
        for clave, rpm in zip(("fan1", "fan2"), estado["rpm"]):
            self.lecturas[clave].poner(rpm)
        self.fondo.poner(max((t for t in (cpu, gpu) if t is not None), default=None))

        self.fila_turbo.set_sensitive(estado["turbo_disponible"])
        self.poniendo_turbo = True
        self.turbo.set_active(estado["config"]["turbo"])
        self.poniendo_turbo = False
        self.mostrar_tope(estado)

        modo = estado["config"]["modo"]
        self.opciones_ventilador.marcar(modo)
        self.panel.set_visible(modo == "manual")
        self.curva.poner_actual(self.temperaturas[self.chip])
        if not self.curva.arrastrando:
            self.config = estado["config"]
            self.curva.temperaturas = estado["temperaturas"]
            self.curva.minimo = estado["velocidad_minima"]
            valores = self.config[f"curva_{self.chip}"]
            if valores != self.curva.valores:
                self.curva.poner(valores)

        if not estado["modulo"]:
            self.nota.set_label("Las velocidades intermedias no están disponibles ahora mismo. "
                                "La curva solo alterna entre automático y máximo.")
        elif estado["aplicado"] == "maximo":
            self.nota.set_label("Protección activa: ventiladores al máximo hasta que se enfríe.")
        else:
            self.nota.set_label("Arrastra los puntos. La línea discontinua es la temperatura actual.")


class Aplicacion(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID_APP, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self.hoja = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.hoja, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.poner_estilo(cargar_estilo())

    def poner_estilo(self, estilo):
        self.estilo = estilo
        self.hoja.load_from_path(str(CARPETA / f"{estilo}.css"))

    def do_activate(self):
        ventana = self.get_active_window() or Ventana(application=self)
        ventana.present()


if __name__ == "__main__":
    GLib.set_prgname(ID_APP)
    Aplicacion().run()
