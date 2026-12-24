/*
 * cpko_stub.c - weak stubs for the modem-side (CP) symbols that the ZTE
 * AP drivers link against.
 *
 * The vendor build links the AP kernel together with drivers/cpko/cpko.ko,
 * which exports the modem RPC/AT/NV entry points through
 * struct cpps_callbacks.  Upstream only ships the source of cpko_main.c
 * (obj-m, not wired into Kconfig) and no prebuilt binary, so a standalone
 * AP build has unresolved references.
 *
 * Every symbol below is defined __weak: if a real implementation ever gets
 * linked in, it wins.  The functions are intentionally declared without
 * prototypes (K&R style) so the definitions stay compatible with whatever
 * prototypes the callers use.
 *
 * build-kernel.sh appends more stubs automatically when the final link
 * reports further undefined symbols (see append_undefined_stubs()).
 */

#include <linux/kernel.h>
#include <linux/module.h>

#define STUB(name) __weak int name() { return 0; }

/* --- AT / PS channel (zpsi) ------------------------------------------------ */
STUB(zAti_GetDualCardStat)
STUB(zAti_CidIsUsed)
STUB(zAti2_IsExCid)
STUB(zAti2_Send)
STUB(zAti2_Open)
STUB(zAti2_RegRecvCb)
STUB(zAt_AutoTestInit)
STUB(zUsat_SendAtCmd)
STUB(zUsat_RegisterSendMsgFun)

/* --- AMT ------------------------------------------------------------------- */
STUB(TransdataToAmtApp)
STUB(RegSendDataToAmtAppFunction)
STUB(AmtAgent_ComposeAndProcess)

/* --- LPM / interrupt ------------------------------------------------------- */
STUB(zDrvLpm_IrqDisable)
STUB(zDrvLpm_IrqEnable)
STUB(zDrvInt_MaskIrq)
STUB(zDrvInt_UnmaskIrq)
STUB(zDrvXp2xp_Cp2ApWakeupAp)

/* --- PS mode / sleep ------------------------------------------------------- */
STUB(zPs_IsTdMasterMode)
STUB(zPs_IsLteMasterMode)
STUB(zPs_IsFddMasterMode)
STUB(psm_ModemDevSleep)
STUB(psm_ModemSleepCheck)
STUB(psm_ModemSleepTimeGet)
STUB(psm_TimeCompensate)
STUB(psm_GetModemSleepFlagStatus)

/* --- NV / exception -------------------------------------------------------- */
STUB(zOss_NvItemRead)
STUB(zOss_NvItemWrite)
STUB(zOss_NvItemWriteFactory)
STUB(zOss_NvramFlush)
STUB(zOss_ResetNVFactory)
STUB(zOss_GetExceptResetFlag)
STUB(zOss_NvInResume)
STUB(zOss_NvSetErrorAddr)
STUB(zSys_ExceptReboot)

/* --- misc ------------------------------------------------------------------ */
STUB(at_local_wakelock_timeout)
STUB(hal_Comm_Soft_Reset)
STUB(icp_rpmsg_get_waitq)
STUB(skb_sys_pool_alloc)
STUB(Comm_Read_CP_TO_AP_Data)
STUB(Comm_Write_AP_TO_CP_Data)
STUB(zx_comptimer_curvalue)
STUB(zFreeDlBuf)
STUB(zGetUpLinkSduSize)
STUB(zPutSkb2Psbuf)
STUB(psnet_get_pschid_stat_all)
STUB(psnet_set_pschid_stat_by_sim)
STUB(psnet_get_flow_statistic_by_sim)
STUB(psnet_reset_stat_by_sim)
STUB(psnet_set_pschid_stat)
