#!/usr/bin/python3
"""Ventana de rendimiento: modo de energía y ventiladores del HP Omen."""

import json
import os
import socket
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from curva import Curva  # noqa: E402

ID_APP = "io.github.jrc191.OmenVentiladores"
RUTA_SOCKET = os.environ.get("OMEN_SOCKET", "/run/omen-ventiladores/control.sock")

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


def etiqueta(texto, clase, **kwargs):
    return Gtk.Label(label=texto, xalign=0, css_classes=[clase], **kwargs)


class Lectura(Gtk.Box):
    def __init__(self, nombre):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                         css_classes=["lectura"])
        self.valor = etiqueta("–", "valor")
        self.append(etiqueta(nombre, "nombre"))
        self.append(self.valor)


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


class Ventana(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(title="Omen Ventiladores", default_width=860,
                         default_height=800, **kwargs)
        self.ocupado = False
        self.version = 0
        self.config = None
        self.chip = "cpu"
        self.temperaturas = {"cpu": None, "gpu": None}

        self.aviso = Adw.Banner()
        self.avisos = Adw.ToastOverlay()
        pagina = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=8,
                         margin_bottom=24, margin_start=24, margin_end=24)
        self.avisos.set_child(Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=pagina))
        vista = Adw.ToolbarView()
        vista.add_top_bar(Adw.HeaderBar())
        vista.add_top_bar(self.aviso)
        vista.set_content(self.avisos)
        self.set_content(vista)

        pagina.append(self.crear_lecturas())
        pagina.append(etiqueta("MODO DE ENERGÍA", "seccion", margin_top=12))
        self.opciones_energia = Opciones(ENERGIA, lambda perfil: self.energia.poner(perfil))
        pagina.append(self.opciones_energia)
        pagina.append(etiqueta("VENTILADORES", "seccion", margin_top=12))
        self.opciones_ventilador = Opciones(VENTILADORES, self.al_elegir_modo)
        pagina.append(self.opciones_ventilador)
        self.panel = self.crear_panel()
        pagina.append(self.panel)

        self.energia = Energia(self.mostrar_energia, self.avisar)
        self.refrescar()
        self.temporizador = GLib.timeout_add_seconds(2, self.refrescar)
        self.connect("close-request", self.al_cerrar)

    def crear_lecturas(self):
        fila = Gtk.Box(spacing=12, homogeneous=True)
        self.lecturas = {}
        for clave, nombre in (("cpu", "CPU"), ("gpu", "Gráfica"),
                              ("fan1", "Ventilador CPU"), ("fan2", "Ventilador gráfica")):
            self.lecturas[clave] = Lectura(nombre)
            fila.append(self.lecturas[clave])
        return fila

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

        self.curva = Curva()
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
        self.panel.set_sensitive(False)
        for lectura in self.lecturas.values():
            lectura.valor.set_label("–")

    def mostrar_energia(self, perfil):
        self.opciones_energia.set_sensitive(perfil is not None)
        self.opciones_energia.marcar(perfil)

    def mostrar(self, estado):
        self.aviso.set_title("Este equipo no permite controlar los ventiladores")
        self.aviso.set_revealed(not estado["compatible"])
        self.opciones_ventilador.set_sensitive(estado["compatible"])
        self.panel.set_sensitive(estado["compatible"])

        cpu, gpu = estado["cpu"], estado["gpu"]
        self.temperaturas = {"cpu": cpu, "gpu": gpu}
        self.lecturas["cpu"].valor.set_label("–" if cpu is None else f"{cpu} °C")
        self.lecturas["gpu"].valor.set_label("En reposo" if gpu is None else f"{gpu} °C")
        for clave, rpm in zip(("fan1", "fan2"), estado["rpm"]):
            self.lecturas[clave].valor.set_label("–" if rpm is None else f"{rpm} rpm")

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
            self.nota.set_label("Temperatura muy alta: ventiladores al máximo para proteger el equipo.")
        else:
            self.nota.set_label("Arrastra los puntos. La línea discontinua es la temperatura actual.")


class Aplicacion(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID_APP, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        estilo = Gtk.CssProvider()
        estilo.load_from_path(str(Path(__file__).with_name("estilo.css")))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), estilo, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        ventana = self.get_active_window() or Ventana(application=self)
        ventana.present()


if __name__ == "__main__":
    GLib.set_prgname(ID_APP)
    Aplicacion().run()
