/*
 * zpsi_api.h
 *
 * PS (packet service) <-> AP channel definitions, consumed by
 * drivers/soc/zte/rpm/at_io.c and drivers/net/psnet/psnet_io.c.
 * The real header ships with the modem SDK and is missing from the
 * mainline tree; only the types/constants referenced by those two files
 * are reconstructed here.
 */
#ifndef _ZPSI_API_H_
#define _ZPSI_API_H_

#include <linux/types.h>
#include <linux/cp_types.h>

/* logical AT / PS channels */
typedef enum {
	ZATI2_CHIND_AT = 0,
	ZATI2_CHIND_PSD,
	ZATI2_CHIND_PSDV6,
	ZATI2_CHIND_TURN_PSD,
	ZATI2_CHIND_TURN_AT,
	ZATI2_CHIND_MAX,
} T_zAti2_CtrmChInd;

/* receive callback installed through zAti2_RegRecvCb() */
typedef int (*T_ZAti2_AtRecvFunc)(unsigned char ch_ID, unsigned char *data,
				  unsigned short dataLen,
				  T_zAti2_CtrmChInd chInd);

/* send callback installed through zUsat_RegisterSendMsgFun() */
typedef int (*ZUSAT_SENDATCMDTOACCESSCHANNEL_FUNC)(UINT8 *data, UINT16 dataLen);

#ifndef ZATI2_SUCCESS
#define ZATI2_SUCCESS   0
#define ZATI2_ERROR     1
#endif

/*
 * Modem-side (cpko.ko) entry points.  psnet_io.c and at_io.c call them
 * directly in the non-USE_CPPS_KO build, but the mainline tree has no
 * prototype outside struct cpps_callbacks.  The real implementations come
 * from cpko.ko; cpko_stub.c provides __weak stubs so the AP kernel links.
 * Signatures follow the cpps_callbacks members in include/linux/module.h.
 */
int zAti2_Send(unsigned char ch_id, unsigned char *data, unsigned short dataLen,
               unsigned int chInd);
int zAti2_Open(unsigned char ch_id);
unsigned short zGetUpLinkSduSize(void);
int zAti2_RegRecvCb(T_ZAti2_AtRecvFunc cb);
void zUsat_RegisterSendMsgFun(ZUSAT_SENDATCMDTOACCESSCHANNEL_FUNC cb);
void zUsat_SendAtCmd(unsigned int ch_id, const unsigned char *data,
                     unsigned short dataLen, unsigned int chInd);
unsigned int zAt_AutoTestInit(void);

#endif /* _ZPSI_API_H_ */
