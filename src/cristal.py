"""Piezas del estilo Cristal: fondo de luces, medidores y control segmentado."""

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Graphene, Gsk, Gtk  # noqa: E402

# Del frío al calor: azul, morado, naranja y rojo.
ESCALA = (
    (45, (0.04, 0.52, 1.00)),
    (65, (0.75, 0.35, 0.95)),
    (80, (1.00, 0.62, 0.04)),
    (90, (1.00, 0.27, 0.23)),
)


def color_temperatura(temperatura):
    if temperatura <= ESCALA[0][0]:
        return ESCALA[0][1]
    for (t0, c0), (t1, c1) in zip(ESCALA, ESCALA[1:]):
        if temperatura <= t1:
            p = (temperatura - t0) / (t1 - t0)
            return tuple(a + (b - a) * p for a, b in zip(c0, c1))
    return ESCALA[-1][1]


def rgba(color, alfa=1.0):
    tinta = Gdk.RGBA()
    tinta.red, tinta.green, tinta.blue = color
    tinta.alpha = alfa
    return tinta


def rectangulo(x, y, ancho, alto):
    return Graphene.Rect().init(x, y, ancho, alto)


def animar(widget, desde, hasta, duracion, al_avanzar):
    """Con las animaciones del sistema apagadas, el cambio es instantáneo."""
    animacion = Adw.TimedAnimation.new(
        widget, desde, hasta, duracion, Adw.CallbackAnimationTarget.new(al_avanzar))
    animacion.set_easing(Adw.Easing.EASE_IN_OUT_CUBIC)
    animacion.play()
    return animacion


class Fondo(Gtk.Widget):
    """Negro con luces difuminadas del color de la temperatura.

    Solo se redibuja cuando cambia, para no gastar batería ni gráfica.
    """

    LUCES = ((0.12, 0.05, 0.75, 0.50, 0), (0.95, 0.40, 0.70, 0.36, 14), (0.25, 1.0, 0.80, 0.30, -14))

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True)
        self.temperatura = 45.0
        self.destino = 45.0
        self.animacion = None

    def poner(self, temperatura):
        if temperatura is None or abs(temperatura - self.destino) < 2:
            return
        self.destino = temperatura
        if self.animacion:
            self.animacion.pause()
        self.animacion = animar(self, self.temperatura, temperatura, 1200, self.avanzar)

    def avanzar(self, valor):
        self.temperatura = valor
        self.queue_draw()

    def do_snapshot(self, lienzo):
        ancho, alto = self.get_width(), self.get_height()
        zona = rectangulo(0, 0, ancho, alto)
        lienzo.append_color(rgba((0, 0, 0)), zona)
        for x, y, radio, alfa, desvio in self.LUCES:
            color = color_temperatura(self.temperatura + desvio)
            paradas = []
            for posicion in (0, 0.25, 0.5, 0.75, 1):
                parada = Gsk.ColorStop()
                parada.offset = posicion
                parada.color = rgba(color, alfa * (1 - posicion) ** 2)
                paradas.append(parada)
            r = radio * max(ancho, alto)
            lienzo.append_radial_gradient(
                zona, Graphene.Point().init(ancho * x, alto * y), r, r, 0, 1, paradas)


class Difuminado(Adw.Bin):
    """Desvanece el borde superior de lo que se desplaza, en vez de cortarlo."""

    ALTO = 36

    def __init__(self, desplazable):
        super().__init__(child=desplazable)
        self.activo = False
        self.posicion = desplazable.get_vadjustment()
        self.posicion.connect("value-changed", lambda *_: self.queue_draw())

    def do_snapshot(self, lienzo):
        recorrido = min(1.0, self.posicion.get_value() / self.ALTO)
        if not self.activo or recorrido <= 0:
            Adw.Bin.do_snapshot(self, lienzo)
            return
        paradas = []
        for posicion, alfa in ((0, 1 - recorrido), (1, 1)):
            parada = Gsk.ColorStop()
            parada.offset = posicion
            parada.color = rgba((0, 0, 0), alfa)
            paradas.append(parada)
        lienzo.push_mask(Gsk.MaskMode.ALPHA)
        lienzo.append_linear_gradient(
            rectangulo(0, 0, self.get_width(), self.get_height()),
            Graphene.Point().init(0, 0), Graphene.Point().init(0, self.ALTO), paradas)
        lienzo.pop()
        Adw.Bin.do_snapshot(self, lienzo)
        lienzo.pop()


class Medidor(Gtk.Overlay):
    """Arco con el valor en el centro."""

    def __init__(self, nombre, es_temperatura):
        super().__init__(hexpand=True)
        self.arco = Arco()
        self.set_child(self.arco)
        self.es_temperatura = es_temperatura
        caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                       halign=Gtk.Align.CENTER, can_target=False)
        self.valor = Gtk.Label(label="–", css_classes=["medida"])
        self.unidad = Gtk.Label(css_classes=["unidad"])
        caja.append(self.valor)
        caja.append(self.unidad)
        self.add_overlay(caja)
        self.add_overlay(Gtk.Label(label=nombre, css_classes=["pie-medidor"],
                                   valign=Gtk.Align.END, can_target=False))

    def poner(self, numero, vacio="–"):
        self.valor.set_label(vacio if numero is None else str(numero))
        if vacio != "–" and numero is None:
            self.valor.add_css_class("reposo")
        else:
            self.valor.remove_css_class("reposo")
        self.unidad.set_visible(numero is not None)
        self.unidad.set_label("°C" if self.es_temperatura else "rpm")
        if numero is None:
            self.arco.poner(0, (1, 1, 1))
        elif self.es_temperatura:
            self.arco.poner((numero - 30) / 65, color_temperatura(numero))
        else:
            self.arco.poner(numero / 5700, (0.39, 0.82, 1.0))


class Arco(Gtk.Widget):
    INICIO, GIRO = 135, 270

    def __init__(self):
        super().__init__(width_request=124, height_request=136)
        self.fraccion = 0.0
        self.color = (1, 1, 1)
        self.destino = None
        self.animacion = None

    def poner(self, fraccion, color):
        fraccion = max(0.0, min(1.0, fraccion))
        self.color = color
        if fraccion == self.destino:
            return
        self.destino = fraccion
        if self.animacion:
            self.animacion.pause()
        self.animacion = animar(self, self.fraccion, fraccion, 600, self.avanzar)

    def avanzar(self, valor):
        self.fraccion = valor
        self.queue_draw()

    def trazo(self, lienzo, giro, tinta):
        cx, cy, r = self.get_width() / 2, 66, 54
        a, b = math.radians(self.INICIO), math.radians(self.INICIO + giro)
        camino = Gsk.Path.parse(
            f"M {cx + r * math.cos(a):.3f} {cy + r * math.sin(a):.3f} A {r} {r} 0 "
            f"{int(giro > 180)} 1 {cx + r * math.cos(b):.3f} {cy + r * math.sin(b):.3f}")
        pincel = Gsk.Stroke.new(7)
        pincel.set_line_cap(Gsk.LineCap.ROUND)
        lienzo.append_stroke(camino, pincel, tinta)

    def do_snapshot(self, lienzo):
        self.trazo(lienzo, self.GIRO, rgba((1, 1, 1), 0.12))
        if self.fraccion > 0.005:
            self.trazo(lienzo, self.GIRO * self.fraccion, rgba(self.color))


class Segmentado(Gtk.Box):
    """Control segmentado: una píldora clara se desliza hasta la opción elegida."""

    def __init__(self, opciones, al_elegir):
        super().__init__(homogeneous=True, css_classes=["segmentado"])
        self.botones = {}
        self.al_elegir = al_elegir
        self.silencio = False
        self.posicion = None
        self.animacion = None
        for clave, titulo, detalle in opciones:
            boton = Gtk.ToggleButton(label=titulo, tooltip_text=detalle, css_classes=["segmento"])
            if self.botones:
                boton.set_group(next(iter(self.botones.values())))
            boton.connect("toggled", self.al_pulsar, clave)
            self.append(boton)
            self.botones[clave] = boton

    def al_pulsar(self, boton, clave):
        if not boton.get_active():
            return
        indice = float(list(self.botones).index(clave))
        if self.animacion:
            self.animacion.pause()
        if self.posicion is None:
            self.posicion = indice
            self.queue_draw()
        else:
            self.animacion = animar(self, self.posicion, indice, 220, self.avanzar)
        if not self.silencio:
            self.al_elegir(clave)

    def avanzar(self, valor):
        self.posicion = valor
        self.queue_draw()

    def marcar(self, clave):
        if clave in self.botones:
            self.silencio = True
            self.botones[clave].set_active(True)
            self.silencio = False

    def do_snapshot(self, lienzo):
        if self.posicion is not None:
            ancho, alto = self.get_width() / len(self.botones), self.get_height()
            pildora = Gsk.RoundedRect()
            pildora.init_from_rect(rectangulo(ancho * self.posicion, 0, ancho, alto), alto / 2)
            lienzo.push_rounded_clip(pildora)
            lienzo.append_color(rgba((1, 1, 1), 0.24), pildora.bounds)
            lienzo.pop()
        Gtk.Box.do_snapshot(self, lienzo)
