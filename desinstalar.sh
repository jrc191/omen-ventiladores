#!/usr/bin/env bash
# Quita Omen Ventiladores. Uso: sudo bash desinstalar.sh
set -euo pipefail

ID=io.github.jrc191.OmenVentiladores
[[ $EUID -eq 0 ]] || { echo "Ejecútalo con sudo: sudo bash desinstalar.sh"; exit 1; }

systemctl disable --now omen-ventiladores.service omen-ventiladores-modulo.service 2>/dev/null || true
if [[ -e /sys/devices/system/cpu/cpufreq/boost ]]; then
    echo 1 > /sys/devices/system/cpu/cpufreq/boost || true
fi
if [[ -d /sys/module/omen_ventiladores ]]; then
    rmmod omen_ventiladores || true
fi
podman images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null \
    | grep '^localhost/omen-ventiladores-compilador:' | xargs -r podman rmi || true
rm -f /etc/systemd/system/omen-ventiladores.service \
      /etc/systemd/system/omen-ventiladores-modulo.service \
      "/usr/local/share/applications/$ID.desktop" \
      "/usr/local/share/icons/hicolor/scalable/apps/$ID.svg"
rm -rf /usr/local/lib/omen-ventiladores /var/lib/omen-ventiladores
systemctl daemon-reload
echo "Desinstalado. Los ventiladores vuelven a depender de la BIOS."
