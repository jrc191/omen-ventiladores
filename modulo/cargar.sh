#!/usr/bin/env bash
# Compila (solo si el kernel ha cambiado) y carga el módulo omen_ventiladores.
set -euo pipefail

KERNEL=$(uname -r)
FUENTE=/usr/local/lib/omen-ventiladores/modulo
CARPETA=/var/lib/omen-ventiladores/modulos
IMAGEN=localhost/omen-ventiladores-compilador
CABECERAS=/usr/src/kernels/$KERNEL

HUELLA=$(cat "$FUENTE/omen_ventiladores.c" "$FUENTE/Kbuild" | sha256sum | cut -c1-12)
MODULO=$CARPETA/$KERNEL-$HUELLA.ko

compilar() {
    [[ -f $CABECERAS/Makefile ]] || { echo "No están las cabeceras del kernel $KERNEL"; return 1; }
    local fedora paquetes="gcc make elfutils-libelf-devel" opciones=() etiqueta=gcc
    fedora=$(rpm -E %fedora)
    if grep -q '^CONFIG_CC_IS_CLANG=y' "$CABECERAS/.config"; then
        paquetes+=" clang lld llvm"; opciones=(LLVM=1); etiqueta=clang
    fi
    etiqueta+=-$fedora

    if ! podman image exists "$IMAGEN:$etiqueta"; then
        echo "Preparando el compilador (solo la primera vez)..."
        podman build -t "$IMAGEN:$etiqueta" - <<CONTENEDOR
FROM registry.fedoraproject.org/fedora:$fedora
RUN dnf install -y --setopt=install_weak_deps=False $paquetes && dnf clean all
CONTENEDOR
    fi

    local obra=$CARPETA/obra
    mkdir -p "$obra"
    cp "$FUENTE/omen_ventiladores.c" "$FUENTE/Kbuild" "$obra/"
    echo "Compilando para $KERNEL..."
    podman run --rm --network=none --security-opt label=disable \
        -v /usr/src/kernels:/usr/src/kernels:ro -v "$obra:/obra" "$IMAGEN:$etiqueta" \
        make -C "$CABECERAS" M=/obra "${opciones[@]}" clean modules
    rm -f "${CARPETA:?}"/*.ko
    mv "$obra/omen_ventiladores.ko" "$MODULO"
}

mkdir -p "$CARPETA"
[[ -f $MODULO ]] || compilar
chcon -t modules_object_t "$MODULO" 2>/dev/null || true
if [[ -d /sys/module/omen_ventiladores ]]; then
    rmmod omen_ventiladores
fi
insmod "$MODULO"
echo "Módulo cargado."
