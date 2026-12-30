# Omen Ventiladores

Aplicación para controlar con clics los ventiladores de un HP Omen 16-c0xxx (placa 8912) en Bazzite con GNOME.

![Ventana principal](datos/captura.png)

## Modos

| Modo | Qué hace |
| --- | --- |
| Automático | Los controla la BIOS |
| Inteligente | Al máximo cuando la CPU o la gráfica se calientan; automático cuando se enfrían |
| Máximo | Siempre al máximo, hasta que se cambie o se reinicie |

El driver `hp-wmi` solo ofrece automático y máximo en esta placa, así que no hay curva gradual.

## Instalar o actualizar

Descarga el proyecto, abre una terminal en su carpeta y ejecuta:

```bash
sudo bash instalar.sh
```

Después aparece como **Omen Ventiladores** en el menú de aplicaciones. No añade paquetes al sistema ni modifica la imagen de Bazzite.

## Desinstalar

```bash
sudo bash desinstalar.sh
```

## Cómo funciona

- `src/servicio.py`: servicio de systemd. Lee las temperaturas, decide y escribe en `pwm1_enable`. Al pararse devuelve el control a la BIOS.
- `src/app.py`: ventana en GTK 4 y libadwaita. Habla con el servicio por un socket local al que solo acceden los administradores (grupo `wheel`), así que no pide contraseña.

Si la gráfica está dormida no se consulta, para no despertarla ni gastar batería.

## Pruebas

```bash
python3 -m unittest discover tests
```

## Ver el registro

```bash
journalctl -fu omen-ventiladores
```
