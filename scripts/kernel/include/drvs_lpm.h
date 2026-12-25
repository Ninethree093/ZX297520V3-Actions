/*
 * drvs_lpm.h
 *
 * Low power mode (LPM) RAT ids used by drivers/soc/zte/power/zx-cpuidle.c.
 * Only the enum is needed; the actual handlers are modem-side callbacks
 * (zDrvLpm_IrqDisable / zDrvLpm_IrqEnable) which are stubbed in this build.
 */
#ifndef _DRVS_LPM_H_
#define _DRVS_LPM_H_

typedef enum {
	LPM_RAT_TD = 0,
	LPM_RAT_LTE,
	LPM_RAT_W,
	LPM_RAT_MAX,
} LPM_RAT_E;

/* modem-side (cpko.ko) LPM interrupt callbacks, called directly when
 * USE_CPPS_KO is off; cpko_stub.c provides __weak stubs. */
void zDrvLpm_IrqDisable(unsigned int rat);
void zDrvLpm_IrqEnable(unsigned int rat);

#endif /* _DRVS_LPM_H_ */
