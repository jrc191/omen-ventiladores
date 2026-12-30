"""Gráfica de la curva de ventilador: los puntos se arrastran arriba y abajo."""

import math

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402

IZQUIERDA, DERECHA, ARRIBA, ABAJO = 48, 24, 20, 32
TEMP_MIN, TEMP_MAX = 30, 100


def color(texto, alfa=1.0):
    rgba = Gdk.RGBA()
    rgba.parse(texto)
    rgba.alpha = alfa
    return rgba


REJILLA, TEXTO, BLANCO = color("#ffffff", 0.08), color("#ffffff", 0.6), color("#ffffff")


class Curva(Gtk.Widget):
    __gsignals__ = {"cambiada": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, acento, fondo):
        super().__init__(hexpand=True, height_request=260, focusable=True)
        self.acento, self.acento_suave = color(acento), color(acento, 0.2)
        self.fondo = color(fondo)
        self.temperaturas = [40, 50, 60, 70, 80, 90]
        self.valores = [30] * 6
        self.minimo = 25
        self.actual = None
        self.punto = 0
        self.arrastrando = False

        arrastre = Gtk.GestureDrag()
        arrastre.connect("drag-begin", self.al_empezar)
        arrastre.connect("drag-update", self.al_mover)
        arrastre.connect("drag-end", self.al_soltar)
        self.add_controller(arrastre)
        teclado = Gtk.EventControllerKey()
        teclado.connect("key-pressed", self.al_pulsar)
        self.add_controller(teclado)
        foco = Gtk.EventControllerFocus()
        foco.connect("notify::is-focus", lambda *_: self.queue_draw())
        self.add_controller(foco)
        self.describir()

    def describir(self):
        puntos = ", ".join(f"{t} °C {v} %" for t, v in zip(self.temperaturas, self.valores))
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"Curva: {puntos}"])

    def poner(self, valores):
        self.valores = list(valores)
        self.describir()
        self.queue_draw()

    def poner_actual(self, temperatura):
        if temperatura != self.actual:
            self.actual = temperatura
            self.queue_draw()

    def x(self, temperatura):
        ancho = self.get_width() - IZQUIERDA - DERECHA
        return IZQUIERDA + ancho * (temperatura - TEMP_MIN) / (TEMP_MAX - TEMP_MIN)

    def y(self, valor):
        return ARRIBA + (self.get_height() - ARRIBA - ABAJO) * (1 - valor / 100)

    def cambiar(self, valor):
        """Mueve el punto elegido; los vecinos le siguen para que la curva nunca baje."""
        valor = max(self.minimo, min(100, round(valor)))
        self.poner([
            min(v, valor) if i < self.punto else max(v, valor) if i > self.punto else valor
            for i, v in enumerate(self.valores)])

    def tomar_foco(self):
        """Sin que la página se desplace: movería el punto bajo el ratón."""
        visor = self.get_ancestor(Gtk.Viewport)
        if visor:
            visor.set_scroll_to_focus(False)
        self.grab_focus()
        if visor:
            visor.set_scroll_to_focus(True)

    def al_empezar(self, _gesto, x, y):
        self.tomar_foco()
        self.punto = min(range(len(self.valores)),
                         key=lambda i: abs(self.x(self.temperaturas[i]) - x))
        self.arrastrando = True
        self.inicio = y
        self.mover_a(y)

    def al_mover(self, _gesto, _dx, dy):
        self.mover_a(self.inicio + dy)

    def mover_a(self, y):
        alto = self.get_height() - ARRIBA - ABAJO
        self.cambiar(100 * (1 - (y - ARRIBA) / alto))

    def al_soltar(self, *_):
        self.arrastrando = False
        self.emit("cambiada")

    def al_pulsar(self, _control, tecla, _codigo, _estado):
        if tecla in (Gdk.KEY_Left, Gdk.KEY_Right):
            paso = 1 if tecla == Gdk.KEY_Right else -1
            self.punto = max(0, min(len(self.valores) - 1, self.punto + paso))
            self.queue_draw()
        elif tecla in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.cambiar(self.valores[self.punto] + (5 if tecla == Gdk.KEY_Up else -5))
            self.emit("cambiada")
        else:
            return False
        return True

    def escribir(self, lienzo, texto, x, y, tinta=TEXTO, alineacion=0.5):
        capa = self.create_pango_layout(texto)
        capa.set_font_description(Pango.FontDescription("Sans 9"))
        ancho, alto = capa.get_pixel_size()
        lienzo.save()
        lienzo.translate(Graphene.Point().init(x - ancho * alineacion, y - alto / 2))
        lienzo.append_layout(capa, tinta)
        lienzo.restore()

    @staticmethod
    def linea(lienzo, puntos, tinta, grosor):
        trazo = Gsk.PathBuilder()
        trazo.move_to(*puntos[0])
        for punto in puntos[1:]:
            trazo.line_to(*punto)
        pincel = Gsk.Stroke.new(grosor)
        pincel.set_line_join(Gsk.LineJoin.ROUND)
        lienzo.append_stroke(trazo.to_path(), pincel, tinta)

    @staticmethod
    def circulo(lienzo, x, y, radio, tinta):
        trazo = Gsk.PathBuilder()
        trazo.add_circle(Graphene.Point().init(x, y), radio)
        lienzo.append_fill(trazo.to_path(), Gsk.FillRule.WINDING, tinta)

    def do_snapshot(self, lienzo):
        base, derecha = self.y(0), self.get_width() - DERECHA
        for valor in (0, 25, 50, 75, 100):
            self.linea(lienzo, [(IZQUIERDA, self.y(valor)), (derecha, self.y(valor))], REJILLA, 1)
            self.escribir(lienzo, f"{valor} %", IZQUIERDA - 8, self.y(valor), alineacion=1)
        for t in self.temperaturas:
            self.linea(lienzo, [(self.x(t), ARRIBA), (self.x(t), base)], REJILLA, 1)
            self.escribir(lienzo, f"{t} °C", self.x(t), base + 16)

        puntos = [(self.x(t), self.y(v)) for t, v in zip(self.temperaturas, self.valores)]
        completa = [(IZQUIERDA, puntos[0][1]), *puntos, (derecha, puntos[-1][1])]
        area = Gsk.PathBuilder()
        area.move_to(IZQUIERDA, base)
        for punto in completa:
            area.line_to(*punto)
        area.line_to(derecha, base)
        area.close()
        lienzo.append_fill(area.to_path(), Gsk.FillRule.WINDING, self.acento_suave)
        self.linea(lienzo, completa, self.acento, 3)

        if self.actual is not None:
            x = self.x(max(TEMP_MIN, min(TEMP_MAX, self.actual)))
            for y in range(math.ceil(ARRIBA), int(base), 8):
                self.linea(lienzo, [(x, y), (x, min(y + 4, base))], BLANCO, 1.5)

        for i, (x, y) in enumerate(puntos):
            elegido = i == self.punto and (self.arrastrando or self.has_focus())
            self.circulo(lienzo, x, y, 10 if elegido else 8, BLANCO if elegido else self.acento)
            self.circulo(lienzo, x, y, 5, self.acento if elegido else self.fondo)
            if elegido:
                self.escribir(lienzo, f"{self.valores[i]} %", x,
                              y - 20 if y > ARRIBA + 24 else y + 20, BLANCO)
