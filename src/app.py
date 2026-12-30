#!/usr/bin/python3
"""Ventana para manejar los ventiladores del HP Omen."""

import json
import os
import socket
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

ID_APP = "io.github.jrc191.OmenVentiladores"
RUTA_SOCKET = os.environ.get("OMEN_SOCKET", "/run/omen-ventiladores/control.sock")

MODOS = (
    ("auto", "Automático", "Los controla la BIOS, como de fábrica"),
    ("inteligente", "Inteligente", "Al máximo solo cuando el portátil se calienta"),
    ("maximo", "Máximo", "Siempre a tope, hasta que lo cambies o reinicies"),
)
UMBRALES = (
    ("sube_cpu", "CPU: subir al máximo a"),
    ("baja_cpu", "CPU: volver a automático a"),
    ("sube_gpu", "Gráfica: subir al máximo a"),
    ("baja_gpu", "Gráfica: volver a automático a"),
)


def pedir(peticion):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conexion:
        conexion.settimeout(8)
        conexion.connect(RUTA_SOCKET)
        conexion.sendall(json.dumps(peticion).encode() + b"\n")
        with conexion.makefile("rb") as entrada:
            return json.loads(entrada.readline())


class Tarjeta(Gtk.Box):
    def __init__(self, titulo):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.add_css_class("card")
        etiqueta = Gtk.Label(label=titulo, margin_top=14)
        etiqueta.add_css_class("dim-label")
        self.valor = Gtk.Label(label="–", margin_bottom=14)
        self.valor.add_css_class("title-2")
        self.valor.add_css_class("numeric")
        self.append(etiqueta)
        self.append(self.valor)


class Ventana(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(title="Omen Ventiladores", default_width=460,
                         default_height=760, **kwargs)
        self.actualizando = False
        self.ocupado = False
        self.espera_umbrales = 0
        self.version = 0

        self.aviso = Adw.Banner()
        self.avisos = Adw.ToastOverlay()
        pagina = Adw.PreferencesPage()
        self.avisos.set_child(pagina)

        vista = Adw.ToolbarView()
        vista.add_top_bar(Adw.HeaderBar())
        vista.add_top_bar(self.aviso)
        vista.set_content(self.avisos)
        self.set_content(vista)

        pagina.add(self.crear_lecturas())
        pagina.add(self.crear_modos())
        pagina.add(self.crear_umbrales())

        self.refrescar()
        self.temporizador = GLib.timeout_add_seconds(2, self.refrescar)
        self.connect("close-request", self.al_cerrar)

    def crear_lecturas(self):
        grupo = Adw.PreferencesGroup()
        rejilla = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.tarjetas = {}
        for i, (clave, titulo) in enumerate((
            ("cpu", "CPU"), ("gpu", "Gráfica"),
            ("fan1", "Ventilador 1"), ("fan2", "Ventilador 2"),
        )):
            self.tarjetas[clave] = Tarjeta(titulo)
            rejilla.attach(self.tarjetas[clave], i % 2, i // 2, 1, 1)
        grupo.add(rejilla)
        return grupo

    def crear_modos(self):
        self.grupo_modos = Adw.PreferencesGroup(title="Modo")
        self.botones = {}
        primero = None
        for clave, titulo, descripcion in MODOS:
            boton = Gtk.CheckButton(valign=Gtk.Align.CENTER, group=primero)
            primero = primero or boton
            boton.connect("toggled", self.al_cambiar_modo, clave)
            fila = Adw.ActionRow(title=titulo, subtitle=descripcion, activatable_widget=boton)
            fila.add_prefix(boton)
            self.grupo_modos.add(fila)
            self.botones[clave] = boton
        return self.grupo_modos

    def crear_umbrales(self):
        self.grupo_umbrales = Adw.PreferencesGroup(
            title="Temperaturas del modo inteligente", description="En grados (°C)")
        self.filas = {}
        for clave, titulo in UMBRALES:
            fila = Adw.SpinRow.new_with_range(40, 95, 1)
            fila.set_title(titulo)
            fila.connect("notify::value", self.al_cambiar_umbral)
            self.grupo_umbrales.add(fila)
            self.filas[clave] = fila
        return self.grupo_umbrales

    def al_cerrar(self, *_):
        GLib.source_remove(self.temporizador)
        if self.espera_umbrales:
            GLib.source_remove(self.espera_umbrales)
            self.enviar_umbrales()
        return False

    def al_cambiar_modo(self, boton, clave):
        if boton.get_active() and not self.actualizando:
            self.enviar({"cambios": {"modo": clave}})

    def al_cambiar_umbral(self, *_):
        if self.actualizando:
            return
        if self.espera_umbrales:
            GLib.source_remove(self.espera_umbrales)
        self.espera_umbrales = GLib.timeout_add(800, self.enviar_umbrales)

    def enviar_umbrales(self):
        self.espera_umbrales = 0
        self.enviar({"cambios": {c: int(f.get_value()) for c, f in self.filas.items()}})
        return GLib.SOURCE_REMOVE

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
            self.avisos.add_toast(Adw.Toast(title=GLib.markup_escape_text(respuesta["error"])))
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
        self.grupo_modos.set_sensitive(False)
        self.grupo_umbrales.set_sensitive(False)
        for tarjeta in self.tarjetas.values():
            tarjeta.valor.set_label("–")

    def mostrar(self, estado):
        config = estado["config"]
        self.aviso.set_title("Este equipo no permite controlar los ventiladores")
        self.aviso.set_revealed(not estado["compatible"])

        cpu, gpu = estado["cpu"], estado["gpu"]
        self.tarjetas["cpu"].valor.set_label("–" if cpu is None else f"{cpu} °C")
        self.tarjetas["gpu"].valor.set_label("En reposo" if gpu is None else f"{gpu} °C")
        for clave, rpm in zip(("fan1", "fan2"), estado["rpm"]):
            self.tarjetas[clave].valor.set_label("–" if rpm is None else f"{rpm} rpm")

        self.actualizando = True
        self.botones[config["modo"]].set_active(True)
        if not self.espera_umbrales:
            for clave, fila in self.filas.items():
                fila.get_adjustment().set_lower(estado["limites"][clave][0])
                fila.get_adjustment().set_upper(estado["limites"][clave][1])
                fila.set_value(config[clave])
        self.actualizando = False

        self.grupo_modos.set_description(
            "Ahora mismo: al máximo" if estado["al_maximo"] else "Ahora mismo: automático")
        self.grupo_modos.set_sensitive(estado["compatible"])
        self.grupo_umbrales.set_sensitive(
            estado["compatible"] and config["modo"] == "inteligente")


class Aplicacion(Adw.Application):
    def __init__(self):
        super().__init__(application_id=ID_APP, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        ventana = self.get_active_window() or Ventana(application=self)
        ventana.present()


if __name__ == "__main__":
    GLib.set_prgname(ID_APP)
    Aplicacion().run()
