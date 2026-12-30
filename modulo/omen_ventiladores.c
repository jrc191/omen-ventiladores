// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Velocidad manual de los ventiladores en el HP Omen 16-c0xxx (placa 8912).
 *
 * Complementa a hp-wmi, que en esta placa solo ofrece automático y máximo.
 * Usa las mismas órdenes WMI que hp-wmi emplea en otras placas. El firmware
 * recupera el control por sí solo unos 120 s después de la última orden.
 *
 *   echo "30 32" > /sys/devices/platform/omen_ventiladores/objetivo
 *
 * fija 3000 rpm en el ventilador 1 y 3200 rpm en el 2.
 */

#include <linux/acpi.h>
#include <linux/dmi.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/wmi.h>

#define GUID_BIOS		"5FB7F034-2C63-45E9-BE91-3D44E2C707E4"
#define FIRMA			0x55434553
#define ORDEN_GM		0x20008
#define CONSULTA_ACTIVAR	0x10
#define CONSULTA_MAXIMO		0x27
#define CONSULTA_VELOCIDAD	0x2E
#define TAM_DATOS		128

/* En centenares de rpm. Nunca se manda 0: pararía los ventiladores. */
#define VELOCIDAD_MIN		12
#define VELOCIDAD_MAX		60

struct peticion {
	u32 firma;
	u32 orden;
	u32 consulta;
	u32 tam;
	u8 datos[TAM_DATOS];
};

struct respuesta {
	u32 firma;
	u32 codigo;
};

static DEFINE_MUTEX(cerrojo);
static struct platform_device *dispositivo;
static u8 objetivo[2];

/* metodo: 1 sin datos de salida, 2 con hasta 4 bytes. */
static int consultar(u32 consulta, u32 metodo, const u8 *datos, u32 tam)
{
	struct acpi_buffer salida = { ACPI_ALLOCATE_BUFFER, NULL };
	struct acpi_buffer entrada;
	union acpi_object *obj;
	struct peticion *p;
	int ret = 0;

	p = kzalloc(sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;

	p->firma = FIRMA;
	p->orden = ORDEN_GM;
	p->consulta = consulta;
	p->tam = tam;
	memcpy(p->datos, datos, tam);
	entrada.length = sizeof(*p);
	entrada.pointer = p;

	if (ACPI_FAILURE(wmi_evaluate_method(GUID_BIOS, 0, metodo, &entrada, &salida))) {
		ret = -EIO;
		goto liberar;
	}

	obj = salida.pointer;
	if (!obj || obj->type != ACPI_TYPE_BUFFER ||
	    obj->buffer.length < sizeof(struct respuesta)) {
		ret = -EIO;
	} else if (((struct respuesta *)obj->buffer.pointer)->codigo) {
		pr_warn_ratelimited("la consulta 0x%x devolvió el error 0x%x\n", consulta,
				    ((struct respuesta *)obj->buffer.pointer)->codigo);
		ret = -EIO;
	}

liberar:
	kfree(salida.pointer);
	kfree(p);
	return ret;
}

static ssize_t objetivo_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u %u\n", objetivo[0], objetivo[1]);
}

static ssize_t objetivo_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	static const u8 cero[4];
	unsigned int v1, v2;
	u8 nuevo[2];
	int ret;

	if (sscanf(buf, "%u %u", &v1, &v2) != 2)
		return -EINVAL;
	if (v1 < VELOCIDAD_MIN || v1 > VELOCIDAD_MAX ||
	    v2 < VELOCIDAD_MIN || v2 > VELOCIDAD_MAX)
		return -ERANGE;
	nuevo[0] = v1;
	nuevo[1] = v2;

	mutex_lock(&cerrojo);
	ret = consultar(CONSULTA_ACTIVAR, 2, cero, 1);
	if (!ret)
		ret = consultar(CONSULTA_MAXIMO, 1, cero, 4);
	if (!ret)
		ret = consultar(CONSULTA_VELOCIDAD, 1, nuevo, sizeof(nuevo));
	if (!ret)
		memcpy(objetivo, nuevo, sizeof(objetivo));
	mutex_unlock(&cerrojo);

	return ret ? ret : count;
}
static DEVICE_ATTR_RW(objetivo);

static const struct dmi_system_id placas[] = {
	{
		.matches = {
			DMI_MATCH(DMI_BOARD_VENDOR, "HP"),
			DMI_EXACT_MATCH(DMI_BOARD_NAME, "8912"),
		},
	},
	{}
};

static int __init iniciar(void)
{
	int ret;

	if (!dmi_check_system(placas) || !wmi_has_guid(GUID_BIOS))
		return -ENODEV;

	dispositivo = platform_device_register_simple("omen_ventiladores",
						      PLATFORM_DEVID_NONE, NULL, 0);
	if (IS_ERR(dispositivo))
		return PTR_ERR(dispositivo);

	ret = device_create_file(&dispositivo->dev, &dev_attr_objetivo);
	if (ret)
		platform_device_unregister(dispositivo);
	return ret;
}

static void __exit terminar(void)
{
	device_remove_file(&dispositivo->dev, &dev_attr_objetivo);
	platform_device_unregister(dispositivo);
}

module_init(iniciar);
module_exit(terminar);

MODULE_DESCRIPTION("Velocidad manual de ventiladores para HP Omen 16-c0xxx (8912)");
MODULE_AUTHOR("José Ramos Contioso");
MODULE_LICENSE("GPL");
