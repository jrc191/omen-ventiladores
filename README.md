# Omen Ventiladores

Aplicación para controlar con clics los ventiladores de un HP Omen 16-c0xxx (placa 8912) en Bazzite con GNOME.

| Cristal | Omen |
| --- | --- |
| ![Estilo Cristal](datos/captura-cristal.png) | ![Estilo Omen](datos/captura-omen.png) |

El estilo se elige en **Apariencia** y los dos tienen las mismas funciones. En Cristal, las luces del fondo van del azul al rojo según la temperatura.

## Qué hace

- **Modo de energía:** Eco, Equilibrado o Rendimiento. Es el mismo ajuste del menú rápido de GNOME.
- **Turbo de la CPU:** al desactivarlo, el procesador no pasa de su frecuencia base. Equivale a bajar el «estado máximo del procesador» en Windows. Se recuerda al reiniciar.
- **Temperatura máxima de la CPU:** 75, 80, 85 u 88 °C, o el límite de serie. Al llegar a ella, el procesador baja de velocidad en vez de seguir calentándose. Se recuerda al reiniciar. Usa RyzenAdj, que viene con Bazzite.
- **Ventiladores en Auto:** los controla la BIOS.
- **Ventiladores en Manual:** siguen una curva propia para la CPU y otra para la gráfica. Los puntos se arrastran con el ratón o se mueven con las flechas.
- **Ventiladores en Máximo:** siempre a tope, hasta que se cambie o se reinicie.

## Protecciones

- A 92 °C en la CPU u 85 °C en la gráfica, los ventiladores van al máximo aunque la curva diga otra cosa.
- Si un ventilador se para en Manual o Máximo, la app repite la orden de otra forma. A 70 °C o más, van al máximo durante al menos un minuto.
- En Auto es normal que la BIOS los pare en frío. Si siguen parados a 60 °C, la app usa su curva de serie hasta que el equipo se enfría.
- La curva no baja del 25 % ni puede descender al subir la temperatura.
- Si no se puede leer la CPU, o el servicio se detiene, el control vuelve a la BIOS. Tras salir del modo manual puede tardar hasta 2 minutos en notarse.

## Instalar

Descarga el proyecto, abre una terminal en su carpeta y ejecuta:

```bash
sudo bash instalar.sh
```

Después aparece como **Omen Ventiladores** en el menú de aplicaciones. No añade paquetes al sistema ni modifica la imagen de Bazzite.

## Actualizar desde la app

Al abrirse, la app compara su versión con el archivo `VERSION` de la rama `main`. Si hay una nueva, el botón **Actualizar** la descarga y la instala tras pedir la contraseña. El repositorio tiene que ser público.

Para publicar una versión basta con subir el número de `VERSION` y fusionar en `main`.

## Desinstalar

```bash
sudo bash desinstalar.sh
```

## Cómo funciona

- `src/servicio.py`: servicio de systemd. Lee las temperaturas, decide y escribe en `pwm1_enable`. Al pararse devuelve el control a la BIOS.
- `modulo/`: módulo del kernel que permite velocidades intermedias en la placa 8912, porque `hp-wmi` solo ofrece automático y máximo en ella. Se compila en un contenedor y se vuelve a compilar solo cuando cambia el kernel. Requiere Secure Boot desactivado. Si no está disponible, la curva alterna entre automático y máximo.
- `src/app.py`, `src/curva.py` y `src/cristal.py`: ventana en GTK 4 y libadwaita. Habla con el servicio por un socket local al que solo acceden los administradores (grupo `wheel`), así que no pide contraseña.

Si la gráfica está dormida no se consulta, para no despertarla ni gastar batería.

## Pruebas

```bash
python3 -m unittest discover tests
```

## Ver el registro

```bash
journalctl -fu omen-ventiladores
journalctl -u omen-ventiladores-modulo
```
