/*
 * pub_debug_info.h
 *
 * ZTE "sc_debug_info" AP-side debug ring.  The real implementation lives in
 * drivers/misc/zcat/debug_info.c but is compiled out unless
 * _USE_ZXIC_DEBUG_INFO is defined, and it depends on modem-side shared memory.
 *
 * For the mainline rebuild we keep the macro names and turn every record
 * call into a no-op.
 */
#ifndef __PUB_DEBUG_INFO_H__
#define __PUB_DEBUG_INFO_H__

#include <linux/types.h>
#include <linux/kernel.h>

#define MODULE_ID_OS              "OS"
#define MODULE_ID_SANE_VALUE      "SANE"
#define MODULE_ID_I2C_ACCESS      "I2C"
#define MODULE_ID_AP_JFFS2        "AP_JFFS2"
#define MODULE_ID_AP_MMC          "AP_MMC"
#define MODULE_ID_AP_NAND         "AP_NAND"
#define MODULE_ID_AP_PSM          "AP_PSM"
#define MODULE_ID_AP_REBOOT       "AP_REBOOT"
#define MODULE_ID_AP_TSC          "AP_TSC"
#define MODULE_ID_AP_USB          "AP_USB"
#define MODULE_ID_AP_WIFI         "AP_WIFI"

static inline int sc_debug_info_record(const char *id, const char *format, ...)
{
	return 0;
}

static inline void early_debug_info_init(void) { }
static inline unsigned int debug_info_init(void) { return 0; }

#endif /* __PUB_DEBUG_INFO_H__ */
