/*
 * probe_usb.c - UZ901 bare-metal "USB probe" stub (no flash access).
 *
 * Loaded by U-Boot bootm as a legacy uImage (load = entry = 0x21100000).
 * Its only job is to prove that arbitrary code runs after
 * "Starting kernel ..." and to give the host a visible 0/1 output channel
 * without a UART: toggle the DWC2 OTG Soft-Disconnect bit (DCTL.SDIS,
 * core base 0x01500000 + 0x804, bit 1).  The host sees the USB device
 * 1337:0042 disappear / reappear in a fixed rhythm.
 *
 * Pattern: N_CYCLES x (disconnect 4 s, reconnect 3 s), then stay connected
 * and spin forever.  Timing uses the arch counter CNTPCT (CNTFRQ read at
 * entry; falls back to 26 MHz); if the counter does not advance a guard
 * loop bails out.
 *
 * NOTE: _start is defined FIRST so that the linked .text begins with it
 * (uImage load = entry = 0x21100000).
 *
 * Build (see .github/workflows/probe-stub.yml):
 *   arm-none-eabi-gcc -nostdlib -nostartfiles -ffreestanding -O2 -marm \
 *       -march=armv7-a -Wl,-Ttext=0x21100000 -Wl,-e,_start -o probe_usb.elf probe_usb.c
 *   arm-none-eabi-objcopy -O binary probe_usb.elf probe_usb.bin
 */
#include <stdint.h>

#define DWC2_DCTL   (*(volatile uint32_t *)0x01500804UL)
#define DCTL_SDIS   (1u << 1)

#define N_CYCLES    6
#define OFF_SEC     4
#define ON_SEC      3

static uint32_t read_cntfrq(void);
static void wait_sec(uint32_t freq, uint32_t sec);

void _start(void)
{
    uint32_t freq = read_cntfrq();
    int i;

    if (freq == 0 || freq > 200000000u)
        freq = 26000000u;

    for (i = 0; i < N_CYCLES; i++) {
        DWC2_DCTL = DWC2_DCTL | DCTL_SDIS;      /* disconnect */
        wait_sec(freq, OFF_SEC);
        DWC2_DCTL = DWC2_DCTL & ~DCTL_SDIS;     /* reconnect */
        wait_sec(freq, ON_SEC);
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

static void wait_sec(uint32_t freq, uint32_t sec)
{
    uint64_t t0 = cntpct();
    uint64_t target = t0 + (uint64_t)freq * sec;
    uint32_t guard = 0;

    for (;;) {
        if (cntpct() >= target)
            break;
        if (++guard > 0x10000000u)
            break;      /* counter not running - don't hang here forever */
    }
}
