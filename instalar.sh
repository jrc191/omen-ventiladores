#!/usr/bin/env bash
# Instala o actualiza Omen Ventiladores. Uso: sudo bash instalar.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

ID=io.github.jrc191.OmenVentiladores
LIB=/usr/local/lib/omen-ventiladores
APPS=/usr/local/share/applications
ICONOS=/usr/local/share/icons/hicolor/scalable/apps
UNIDADES=/etc/systemd/system
ESTADO=/var/lib/omen-ventiladores

[[ $EUID -eq 0 ]] || { echo "Ejecútalo con sudo: sudo bash instalar.sh"; exit 1; }

compgen -G "/sys/devices/platform/hp-wmi/hwmon/hwmon*/pwm1_enable" >/dev/null \
    || { echo "Este equipo no expone pwm1_enable: no se instala nada."; exit 1; }
/usr/bin/python3 -c 'import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Adw, Gsk; Adw.ToolbarView; Gsk.PathBuilder' 2>/dev/null \
    || { echo "Falta GTK 4.14 / libadwaita 1.4 para Python: no se instala nada."; exit 1; }

systemctl stop omen-ventiladores.service 2>/dev/null || true

# Retira el script anterior, que usaba el mismo nombre de servicio.
rm -f /usr/local/bin/omen-ventiladores /etc/omen-ventiladores.conf

install -d "$LIB/modulo" "$APPS" "$ICONOS" "$ESTADO"
install -m 644 src/servicio.py src/app.py src/curva.py src/estilo.css VERSION actualizar.sh "$LIB/"
install -m 644 modulo/omen_ventiladores.c modulo/Kbuild modulo/cargar.sh "$LIB/modulo/"
install -m 644 "datos/$ID.desktop" "$APPS/"
install -m 644 "datos/$ID.svg" "$ICONOS/"
install -m 644 datos/omen-ventiladores.service datos/omen-ventiladores-modulo.service "$UNIDADES/"

if command -v restorecon >/dev/null; then
    restorecon -R "$LIB" "$APPS/$ID.desktop" "$ICONOS/$ID.svg" \
        "$UNIDADES"/omen-ventiladores*.service "$ESTADO" || true
fi
if command -v update-desktop-database >/dev/null; then
    update-desktop-database -q "$APPS" || true
fi
touch /usr/local/share/icons/hicolor

systemctl daemon-reload
systemctl enable --quiet omen-ventiladores.service omen-ventiladores-modulo.service
systemctl restart omen-ventiladores.service

echo "Preparando la velocidad manual. La primera vez descarga un compilador y tarda unos minutos..."
if ! systemctl restart omen-ventiladores-modulo.service; then
    echo
    echo "La velocidad manual no ha podido activarse. La app funciona igualmente,"
    echo "pero la curva solo alternará entre automático y máximo. Detalle:"
    journalctl -u omen-ventiladores-modulo.service -n 25 --no-pager
    echo
fi

if systemctl is-active --quiet omen-ventiladores.service; then
    echo "Listo. Busca «Omen Ventiladores» en el menú de aplicaciones."
else
    echo "El servicio no ha arrancado:"
    journalctl -u omen-ventiladores.service -n 20 --no-pager
    exit 1
fi
