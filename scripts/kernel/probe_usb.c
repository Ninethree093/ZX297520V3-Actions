/*
 * probe_usb.c - UZ901 bare-metal "USB probe" stub (no flash access).
 *
 * Loaded by U-Boot bootm as a legacy uImage (payload is position
 * independent; built/linked at 0x21100000, run from 0x20448000).
 *
 * Purpose:
 *   1) prove arbitrary code runs after "Starting kernel ...";
 *   2) provide a host-visible 0/1 channel without a UART by toggling the
 *      DWC2 OTG Soft-Disconnect bit (DCTL.SDIS, core base 0x01500000 +
 *      0x804, bit 1).  The host sees the USB port detach / re-attach.
 *
 * Pattern (pulse calibration build):
 *   settle 1 s, then N_PULSES x (disconnect OFF_MS, reconnect ON_MS),
 *   finally stay connected and spin forever.
 *
 * Timing uses the arch counter CNTPCT (CNTFRQ read at entry; falls back to
 * 26 MHz); if the counter does not advance a guard loop bails out.
 *
 * Build (see .github/workflows/probe-stub.yml):
 *   arm-none-eabi-gcc -nostdlib -nostartfiles -ffreestanding -O2 -marm \
 *       -march=armv7-a -Wl,-Ttext=0x21100000 -Wl,-e,_start -o probe_usb.elf probe_usb.c
 *   arm-none-eabi-objcopy -O binary probe_usb.elf probe_usb.bin
 */
#include <stdint.h>

#define DWC2_DCTL   (*(volatile uint32_t *)0x01500804UL)
#define DCTL_SDIS   (1u << 1)

#define N_PULSES    4
#define SETTLE_MS   1000
#define OFF_MS      700
#define ON_MS       3000

static uint32_t read_cntfrq(void);
static void wait_ms(uint32_t freq, uint32_t ms);

void _start(void)
{
    uint32_t freq = read_cntfrq();
    int i;

    if (freq == 0 || freq > 200000000u)
        freq = 26000000u;

    wait_ms(freq, SETTLE_MS);
    for (i = 0; i < N_PULSES; i++) {
        DWC2_DCTL = DWC2_DCTL | DCTL_SDIS;      /* disconnect */
        wait_ms(freq, OFF_MS);
        DWC2_DCTL = DWC2_DCTL & ~DCTL_SDIS;     /* reconnect */
        wait_ms(freq, ON_MS);
    }
    DWC2_DCTL = DWC2_DCTL & ~DCTL_SDIS;

    for (;;)
        __asm__ volatile("nop");
}

static inline uint64_t cntpct(void)
{
    uint32_t lo, hi;
    __asm__ volatile("mrrc p15, 0, %0, %1, c14" : "=r" (lo), "=r" (hi));
    return ((uint64_t)hi << 32) | lo;
}

static uint32_t read_cntfrq(void)
{
    uint32_t v;
    __asm__ volatile("mrc p15, 0, %0, c14, c0, 0" : "=r" (v));
    return v;
}

static void wait_ms(uint32_t freq, uint32_t ms)
{
    uint64_t t0 = cntpct();
    uint64_t target = t0 + (uint64_t)(freq / 1000u) * ms;
    uint32_t guard = 0;

    for (;;) {
        if (cntpct() >= target)
            break;
        if (++guard > 0x10000000u)
            break;      /* counter not running - don't hang here forever */
    }
}
