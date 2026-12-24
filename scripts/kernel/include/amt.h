/*
 * amt.h
 *
 * AMT (modem test tool) channel glue.  The real implementations live in the
 * modem-side CP software; here we only need the prototypes so that
 * drivers/soc/zte/rpm/amt_io.c compiles.  Weak no-op definitions are provided
 * by scripts/kernel/cpko_stub.c.
 */
#ifndef _AMT_H_
#define _AMT_H_

#include <linux/cp_types.h>

typedef UINT32 (*T_RegSendDataToAmtAppFunction)(UINT8 *buf, UINT32 buf_len);

extern int TransdataToAmtApp(unsigned int chid, const void *buffer, unsigned int length);
extern int RegSendDataToAmtAppFunction(T_RegSendDataToAmtAppFunction func);
extern int AmtAgent_ComposeAndProcess(const void *buffer, unsigned int length);

#endif /* _AMT_H_ */
