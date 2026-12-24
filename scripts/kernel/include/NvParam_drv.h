/*
 * NvParam_drv.h
 *
 * NV item table used by drivers/soc/zte/tsc and drivers/watchdog/zx_soft_wdt.
 * The real NV layout lives in the (missing) modem-side driver; the values
 * below are only used as opaque keys for zOss_NvItemRead/Write, which are
 * stubbed on this build, so any unique offset works.
 */
#ifndef _NVPARAM_DRV_H_
#define _NVPARAM_DRV_H_

#include <linux/types.h>

/* NV item keys */
#define tsc_config      0x00000001
#define wdtSwitch       0x00000002
#define wdtPriority     0x00000003

/* base of the public NV area */
#define DRV_PUB_NV_ADDR             0x00000000

/* per-item payload size */
#define NV_SIZE_tsc_config          (sizeof(T_SYS_NV_TSC_CONFIG))
#define NV_SIZE_wdtSwitch           4
#define NV_SIZE_wdtPriority         4

#define DRV_SYS_NV_ITEM_ADDR(x)     ((unsigned int)(DRV_PUB_NV_ADDR + ((x) << 8)))
#define DRV_SYS_NV_ITEM_SIZE(x)     NV_SIZE_##x

#define THRESHOLD_NUM               10

typedef struct {
	u8 THROSHOLD_0;
	u8 THROSHOLD_1;
	u8 THROSHOLD_2;
	u8 THROSHOLD_3;
	u8 THROSHOLD_4;
	u8 THROSHOLD_5;
	u8 THROSHOLD_6;
	u8 THROSHOLD_7;
	u8 THROSHOLD_8;
	u8 THROSHOLD_9;
} T_SYS_NV_TSC_THRESHOD;

typedef struct {
	T_SYS_NV_TSC_THRESHOD Threshods[8];
	u8 DetectEn;
	u8 Modemrate_En;
	u8 Dfs_En;
	u8 TansmitPower_En;
	u8 Aprate_En;
	u8 User_En;
	u8 AdcRFd_En;
	u8 Wifi_RateLmite_En;
} T_SYS_NV_TSC_CONFIG;

#endif /* _NVPARAM_DRV_H_ */
