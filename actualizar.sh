#!/usr/bin/env bash
# Descarga la última versión de GitHub y la instala. Lo ejecuta la app con pkexec.
set -euo pipefail

URL=https://codeload.github.com/jrc191/omen-ventiladores/tar.gz/refs/heads/main

main() {
    [[ $EUID -eq 0 ]] || { echo "Necesita permisos de administrador."; exit 1; }
    local obra
    obra=$(mktemp -d /var/tmp/omen-ventiladores.XXXXXX)
    curl -fsSL --proto '=https' --max-time 120 "$URL" -o "$obra/version.tar.gz" \
        || { echo "No se pudo descargar la actualización."; exit 1; }
    mkdir "$obra/fuente"
    tar -xzf "$obra/version.tar.gz" -C "$obra/fuente" --strip-components=1 --no-same-owner
    bash "$obra/fuente/instalar.sh"
    rm -rf "${obra:?}"
}

# Dentro de una función para que bash lo lea entero: el instalador reemplaza este archivo.
main "$@"
exit
