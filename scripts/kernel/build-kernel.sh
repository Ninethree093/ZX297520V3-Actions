#!/usr/bin/env bash
#
# build-kernel.sh - rebuild the UZ901 (ZX297520V3, 8M SPI NOR) Linux 3.4.110-rt140
# kernel from the public zx297520v3-mainline/linux-3.4 tree and package it in the
# exact layout the stock U-Boot loader expects.
#
# Inputs (all in this directory):
#   include/                 missing headers reconstructed for the mainline tree
#   cpko_stub.c              weak stubs for modem-side (cpko) symbols
#   uz901_8m.fragment        kernel config fragment merged over zx297510ufi_defconfig
#   cpuap_hdr_384.bin        stock 384-byte cpuap header (reused verbatim)
#   pack_cpuap.py            uImage + LZMA chunk packer
#   autostub.py              link-error -> weak stub generator
#
# Env:
#   WORK   scratch dir (default ./kbuild)      OUT   output dir (default ./out)
#   JOBS   parallel make jobs (default nproc)   SKIP_TC=1 skip toolchain install
#   DEBUG_USB_CONSOLE=1  RAM-boot debug build: merge uz901_8m_debug.fragment
#                        (g_serial CDC-ACM) + zx_bootlog patches so every
#                        printk from start_kernel is streamed over USB (0525:a4a8)
#
set -euo pipefail
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK=${WORK:-$PWD/kbuild}
OUT=${OUT:-$PWD/out}
JOBS=${JOBS:-$(nproc)}
SRC=$WORK/linux-3.4
CROSS=arm-linux-gnueabi-
SRC_URL="https://codeload.github.com/zx297520v3-mainline/linux-3.4/tar.gz/refs/heads/master"

mkdir -p "$WORK" "$OUT"

# ---------------------------------------------------------------------------
# 1. cross toolchain: Ubuntu/Linaro gcc 4.9.2 arm-linux-gnueabi (soft float),
#    the same generation as the stock "gcc 4.9.4 (Buildroot 2015.08.1)".
#    Packages come from old-releases.ubuntu.com and are unpacked straight into /.
# ---------------------------------------------------------------------------
TC_UNIV=http://old-releases.ubuntu.com/ubuntu/pool/universe/g/gcc-4.9-armel-cross
TC_MAIN=http://old-releases.ubuntu.com/ubuntu/pool/main
TC_DEBS=(
  "$TC_UNIV/gcc-4.9-arm-linux-gnueabi_4.9.2-10ubuntu10cross0.6_amd64.deb"
  "$TC_UNIV/cpp-4.9-arm-linux-gnueabi_4.9.2-10ubuntu10cross0.6_amd64.deb"
  "$TC_UNIV/gcc-4.9-arm-linux-gnueabi-base_4.9.2-10ubuntu10cross0.6_amd64.deb"
  "$TC_UNIV/libgcc-4.9-dev-armel-cross_4.9.2-10ubuntu10cross0.6_all.deb"
  "$TC_UNIV/libgcc1-armel-cross_4.9.2-10ubuntu10cross0.6_all.deb"
  "$TC_MAIN/b/binutils/binutils-arm-linux-gnueabi_2.25.1-6ubuntu1_amd64.deb"
  "$TC_MAIN/c/cross-toolchain-base/libc6-armel-cross_2.21-0ubuntu4cross8_all.deb"
  "$TC_MAIN/c/cross-toolchain-base/libc6-dev-armel-cross_2.21-0ubuntu4cross8_all.deb"
  "$TC_MAIN/c/cross-toolchain-base/linux-libc-dev-armel-cross_4.2.0-7.7cross8_all.deb"
  "$TC_MAIN/m/mpfr4/libmpfr4_3.1.2-1_amd64.deb"
  "$TC_MAIN/i/isl/libisl10_0.11.2-1_amd64.deb"
  "$TC_MAIN/i/isl/libisl13_0.14-1_amd64.deb"
  "$TC_MAIN/c/cloog/libcloog-isl4_0.18.0-2_amd64.deb"
)

install_toolchain() {
  echo "== installing gcc 4.9.2 arm-linux-gnueabi cross toolchain"
  mkdir -p "$WORK/debs"
  for url in "${TC_DEBS[@]}"; do
    f="$WORK/debs/$(basename "$url")"
    [ -s "$f" ] || curl -fsSL --retry 3 -o "$f" "$url"
  done
  # libmpc.so.3 is not in old-releases; every supported runner already has it
  if ! ls /usr/lib/x86_64-linux-gnu/libmpc.so.3 >/dev/null 2>&1; then
    sudo apt-get update -qq && sudo apt-get install -y -qq libmpc3
  fi
  for f in "$WORK"/debs/*.deb; do sudo dpkg -x "$f" /; done
  # the deb only ships arm-linux-gnueabi-gcc-4.9; the kernel wants ...-gcc
  sudo ln -sf /usr/bin/arm-linux-gnueabi-gcc-4.9 /usr/bin/arm-linux-gnueabi-gcc
  sudo ln -sf /usr/bin/arm-linux-gnueabi-cpp-4.9 /usr/bin/arm-linux-gnueabi-cpp
  arm-linux-gnueabi-gcc --version | head -1
  echo "-- cc1 shared library check:"
  ldd /usr/lib/gcc-cross/arm-linux-gnueabi/4.9/cc1 | grep -i "not found" || echo "all cc1 libs resolved"
  echo 'int main(void){return 0;}' > "$WORK/tc_test.c"
  arm-linux-gnueabi-gcc -static "$WORK/tc_test.c" -o "$WORK/tc_test"
  echo "toolchain ok: $(file -b "$WORK/tc_test" 2>/dev/null || echo built)"
}

if [ "${SKIP_TC:-0}" != "1" ]; then
  install_toolchain
fi

# ---------------------------------------------------------------------------
# 2. source tree
# ---------------------------------------------------------------------------
if [ ! -d "$SRC" ]; then
  echo "== downloading $SRC_URL"
  curl -fsSL --retry 3 -o "$WORK/src.tar.gz" "$SRC_URL"
  tar -xzf "$WORK/src.tar.gz" -C "$WORK"
  mv "$WORK/linux-3.4-master" "$SRC"
fi
echo "== source tree: $SRC"

# ---------------------------------------------------------------------------
# 3. apply the missing headers / stubs / Kconfig entries
# ---------------------------------------------------------------------------
echo "== applying headers and stubs"
# the upstream tree carries a dangling symlink for ram_base_config_7520v3.h
rm -f "$SRC/arch/arm/mach-zx297520v3/include/mach/ram_base_config_7520v3.h"
cp --remove-destination "$HERE"/include/*.h "$SRC/include/"
cp --remove-destination "$HERE"/include/mach/*.h "$SRC/arch/arm/mach-zx297520v3/include/mach/"
mkdir -p "$SRC/include/linux/irqchip"
cp --remove-destination "$HERE"/include/linux/irqchip/arm-gic.h "$SRC/include/linux/irqchip/arm-gic.h"

cp "$HERE/cpko_stub.c" "$SRC/drivers/misc/cpko_stub.c"
grep -q 'cpko_stub.o' "$SRC/drivers/misc/Makefile" || \
  echo 'obj-y += cpko_stub.o' >> "$SRC/drivers/misc/Makefile"

# Kconfig symbols referenced by the vendor Makefiles but never defined upstream
if ! grep -q '^config ZX234290_ADC' "$SRC/drivers/mfd/Kconfig"; then
  cat >> "$SRC/drivers/mfd/Kconfig" <<'EOF'

config ZX234290_ADC
	bool "ZX234290 ADC (gpadc)"
	depends on MFD_ZX234290
	default y
	help
	  ADC sub-device of the ZX234290 PMIC (drivers/mfd/zx234290-adc.c).
	  The vendor Makefile already builds it for MFD_ZX234290; this entry
	  only gives the symbol a Kconfig definition.
EOF
fi
if ! grep -q '^config KEYBOARD_ZX234290_UFI' "$SRC/drivers/input/keyboard/Kconfig"; then
  cat >> "$SRC/drivers/input/keyboard/Kconfig" <<'EOF'

config KEYBOARD_ZX234290_UFI
	bool "ZX234290 UFI keypad / PMIC children"
	depends on MFD_ZX234290
	help
	  Gates the zx234290 MFD child registration (regulators, rtc, gpadc)
	  in drivers/mfd/zx234290-core.c.  Required on the UZ901 board.
EOF
fi

# vendor code that still uses the ZX297510 (v2) names under ARCH_ZX297520V3
# 1) zx234290-core.c keys use the v2 AO_GPIO_12/13/14 names; on v3 the same
#    pins are ZX29_GPIO_12/13/14 (mach/gpio.h: GPIO_UFI_RESETKEY=13,
#    GPIO_POWER_ON_INT=14, WIFI=12).
if ! grep -q '^#define AO_GPIO_13' "$SRC/arch/arm/mach-zx297520v3/include/mach/gpio-names.h"; then
  cat >> "$SRC/arch/arm/mach-zx297520v3/include/mach/gpio-names.h" <<'EOF'

/* v2 AO_GPIO aliases for drivers/mfd/zx234290-core.c (UFI keys) */
#define AO_GPIO_12 ZX29_GPIO_12
#define AO_GPIO_13 ZX29_GPIO_13
#define AO_GPIO_14 ZX29_GPIO_14
EOF
fi
# 2) net_other.c defines skb_num_limit as unsigned long while net_other.h and
#    net_ext_modul.c's module_param() declare it int
sed -i 's/^unsigned long skb_num_limit = 6000;/int skb_num_limit = 6000;/' \
  "$SRC/net/core/SI/net_other.c"
# 3) drivers/misc/zcat/logcat_drv_cp.c (built unconditionally) reads a 32-bit
#    ZCAT mode flag from IRAM; the v3 memory.h never defines its address.
if ! grep -q 'IRAM_BASE_ADDR_ZCAT_MODE' "$SRC/arch/arm/mach-zx297520v3/include/mach/memory.h"; then
  cat >> "$SRC/arch/arm/mach-zx297520v3/include/mach/memory.h" <<'EOF'

/* IRAM flags referenced by drivers/misc/zcat/logcat_drv_cp.c and
 * include/linux/ramdump/ramdump_oss.h but never defined for v3 upstream.
 * Placed in spare IRAM after the Linux trace areas; only read through a
 * diagnostic ioctl. */
#define IRAM_BASE_ADDR_ZCAT_MODE    ((unsigned long)ZX_IRAM0_BASE + 0x5400)
#define IRAM_BASE_ADDR_RAMDUMP_MODE ((unsigned long)ZX_IRAM0_BASE + 0x5404)
EOF
fi

# 4) drivers/soc/zte/tsc/zx-tsc.c still uses the v2 IRAM names
#    (IRAM_BASE_ADDR_TPC / _PUB_RF / _SLAVE_AFC).  On v3 the TSC block lives
#    at IRAM_TSC_BASE (mach/iomap.h) and zx-tsc.h addresses it as
#    TSCTRL_TEMPADC1 (+0x100), TSCTRL_TEMPADCRF (+0x108),
#    TSCTRL_TEMPADCRFd (+0x10c).  Map the v2 names onto those words:
#      TPC        -> IRAM_TSC_BASE (memset of the 1K TSC IRAM in init)
#      PUB_RF+0x40-> TSCTRL_TEMPADC1 (+0x100)  [IRAM_TEMPCOMP_DAC]
#      SLAVE_AFC+8 -> TSCTRL_TEMPADCRF (+0x108) [IRAM_TEMPCOMP_RFDDAC]
#      SLAVE_AFC+c -> TSCTRL_TEMPADCRFd (+0x10c) [IRAM_TEMPCOMP_RFDTEMP]
if ! grep -q 'IRAM_BASE_ADDR_TPC' "$SRC/arch/arm/mach-zx297520v3/include/mach/iomap.h"; then
  cat >> "$SRC/arch/arm/mach-zx297520v3/include/mach/iomap.h" <<'EOF'

/* v2 IRAM names still referenced by drivers/soc/zte/tsc/zx-tsc.c.
 * Mapped onto the v3 TSC IRAM block (IRAM_TSC_BASE, see zx-tsc.h TSCTRL_*). */
#define IRAM_BASE_ADDR_TPC        IRAM_TSC_BASE
#define IRAM_BASE_ADDR_SLAVE_AFC  (IRAM_TSC_BASE + 0x100)
#define IRAM_BASE_ADDR_PUB_RF     (IRAM_TSC_BASE + 0xc0)
EOF
fi

# 5) drivers/watchdog/zx_soft_wdt.c stores reboot-reason/thread-statistic data
#    at (IRAM1_BASE_ADDR + 0x2800), 0x800 bytes (PSCPU 0x200 + PHYCPU 0x200 +
#    APCPU 0x400) -- the same layout as v3 memory.h IRAM_BASE_ADDR_LINUX_STATISTIC
#    (ZX_IRAM0_BASE + 0x4C00).  Alias IRAM1_BASE_ADDR so +0x2800 lands there.
#    Also provide the v2 PSBUFFER_MEM_BASE/SIZE names for drivers/usb/core/hcd.c;
#    on v3 there is no PS zero-copy window (vir_addr_ddrnet is 0 in psnet_dev.c,
#    ddrnet is not built), so the window is empty and hcd falls back to
#    dma_map_single() as intended.
if ! grep -q '^#define IRAM1_BASE_ADDR' "$SRC/arch/arm/mach-zx297520v3/include/mach/memory.h"; then
  cat >> "$SRC/arch/arm/mach-zx297520v3/include/mach/memory.h" <<'EOF'

/* v2 IRAM1_BASE_ADDR used by drivers/watchdog/zx_soft_wdt.c: its
 * (IRAM1_BASE_ADDR + 0x2800) block is the v3 LINUX_STATISTIC area. */
#define IRAM1_BASE_ADDR           ((unsigned long)ZX_IRAM0_BASE + 0x2400)
/* no PS zero-copy buffer window on v3 (see drivers/usb/core/hcd.c) */
#define PSBUFFER_MEM_BASE         0
#define PSBUFFER_MEM_SIZE         0
EOF
fi

# 6) drivers/soc/zte/power/zx-pm.c defines psm_record_time_cnt / psm_record_time
#    inside "#ifdef CONFIG_ZX_RAM_CONSOLE", but pm_psm_flag_print() uses them
#    whenever CONFIG_CPU_IDLE=y -> move the definitions out of the guard.
#    zx-cpuidle.h also lacks the extern for zx_idle_get_idle_flag() in the
#    normal (non-recovery) build.
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

p = os.path.join(src, "drivers/soc/zte/power/zx-pm.c")
s = open(p, "r", encoding="latin-1", newline="").read()
defs = ("unsigned int psm_record_time_cnt=0; \t\n"
        "unsigned int psm_record_time= 30; \n"
        "module_param(psm_record_time, uint, 0644);\n")
anchor = "#ifdef CONFIG_ZX_RAM_CONSOLE \n#define\t PM_LOG_SRAM_SIZE"
if defs in s and anchor in s:
    s = s.replace(defs, "", 1)
    s = s.replace(anchor,
                  "/* used by pm_psm_flag_print() regardless of CONFIG_ZX_RAM_CONSOLE */\n"
                  + defs + "\n" + anchor, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched zx-pm.c: moved psm_record_time definitions out of RAM_CONSOLE guard")

h = os.path.join(src, "drivers/soc/zte/power/zx-cpuidle.h")
t = open(h, "r", encoding="latin-1", newline="").read()
if "extern int zx_idle_get_idle_flag(void);" not in t:
    marker = "#endif /* __MACH_ZX_CPU_IDLE_H */"
    add = ("#if !defined(CONFIG_SYSTEM_RECOVERY) && !defined(_USE_TestHarness)\n"
           "extern int zx_idle_get_idle_flag(void);\n"
           "#endif\n\n")
    t = t.replace(marker, add + marker, 1)
    open(h, "w", encoding="latin-1", newline="").write(t)
    print("patched zx-cpuidle.h: extern zx_idle_get_idle_flag")

# drivers/usb/core/hub.c calls hub_release() from hub_activate() (line ~807)
# but the static definition sits much later (~line 1367) and the vendor tree
# dropped the forward declaration -> implicit declaration error.
p = os.path.join(src, "drivers/usb/core/hub.c")
s = open(p, "r", encoding="latin-1", newline="").read()
decl = "static void hub_release(struct kref *kref);\n"
marker = "static inline int hub_is_superspeed(struct usb_device *hdev)"
if "hub_release(struct kref *kref);" not in s and marker in s:
    s = s.replace(marker, decl + "\n" + marker, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched usb/core/hub.c: forward declare hub_release")
PYEOF

# 2b) kernel/sysctl.c: sem_SysEntry is declared but never initialised in this
#     tree; stock userland writes "1" to /proc/sys/kernel/sysentry which calls
#     up(&sem_SysEntry) on an all-zero semaphore -> NULL deref in __up.
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]
p = os.path.join(src, "kernel/sysctl.c")
s = open(p, encoding="latin-1").read()
a = "struct semaphore sem_SysEntry;\n"
b = "struct semaphore sem_SysEntry = __SEMAPHORE_INITIALIZER(sem_SysEntry, 0);\n"
if "struct semaphore sem_SysEntry;" in s:
    s = s.replace(a, b, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched kernel/sysctl.c: initialise sem_SysEntry")
else:
    print("WARN: sysctl.c sem_SysEntry anchor not found (already initialised?)")
PYEOF

# 2c) kernel/printk.c + zx29_uart.c: printk must never block on the ttyS1
#     console.  zx29_uart_console_putc() busy-waits UART_FR_TXFF without any
#     bound; on a RAM-booted kernel (dbg22b, and the normal dbg29 build) the
#     console path stalled the boot inside a pr_info() of zx_pm_context_init
#     while the debug (ring-only printk) builds booted fine.  Skip the console
#     drivers from printk (messages still land in the kernel log buffer and
#     are readable via dmesg / /proc/kmsg) and bound the putc wait as well.
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]
p = os.path.join(src, "kernel/printk.c")
s = open(p, encoding="latin-1").read()
a = ("\tint lock = !early_boot_irqs_disabled && !irqs_disabled_flags(flags) &&\n"
     "\t\t(preempt_count() <= 1) && (current->prio > 62);\n")
b = ("\tint lock = 0; /* zxfix: printk never calls console drivers (unbounded UART TXFF wait) */\n")
if "int lock = 0; /* zxfix" not in s and s.count(a) == 1:
    s = s.replace(a, b, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched kernel/printk.c: console_trylock_for_printk lock=0 (no console output from printk)")
else:
    print("WARN: printk.c lock anchor count %d or already patched" % s.count(a))

p = os.path.join(src, "drivers/tty/serial/zx29_uart.c")
s = open(p, encoding="latin-1").read()
a = ("static void zx29_uart_console_putc(struct uart_port *port, const char c)\n"
     "{\n"
     "\twhile (UART_GET_FR(port) & UART_FR_TXFF)\n"
     "\t\tbarrier();\n"
     "\tUART_PUT_CHAR(port, c);\n"
     "}\n")
b = ("static void zx29_uart_console_putc(struct uart_port *port, const char c)\n"
     "{\n"
     "\tunsigned int zx_spin = 0;\n"
     "\twhile (UART_GET_FR(port) & UART_FR_TXFF) {\n"
     "\t\tif (++zx_spin > 200000)\n"
     "\t\t\treturn;\n"
     "\t\tbarrier();\n"
     "\t}\n"
     "\tUART_PUT_CHAR(port, c);\n"
     "}\n")
if "zx_spin > 200000" not in s and s.count(a) == 1:
    s = s.replace(a, b, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched zx29_uart.c: bounded console_putc TXFF wait")
else:
    print("WARN: zx29_uart.c console_putc anchor count %d or already patched" % s.count(a))
PYEOF

# ---------------------------------------------------------------------------
# 6) every RAM-booted build (debug or not) must survive the same boot blockers
#    the pulse-trace build works around, otherwise the kernel never boots:
#    a) hw spinlock registers read bit0=1 after RAM boot -> bypass the wait
#       and print which lock was busy;
#    b) timer refresh ACK polling loops never see their nibble -> bound them.
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

p = os.path.join(src, "arch/arm/mach-zx297520v3/spinlock.c")
s = open(p, encoding="latin-1").read()
old = ('   while(ioread32(hwlock_regs[hwid])&0x1);\n'
       '   tmp = ioread32(hwlock_regs[hwid]);\n')
new = ('   { unsigned int zx_v = ioread32(hwlock_regs[hwid]);\n'
       '     if (zx_v & 0x1)\n'
       '       printk(KERN_INFO "zxfix: hwlock%lu busy val=%08x bypassed\\n", hwid, zx_v); }\n'
       '   tmp = ioread32(hwlock_regs[hwid]);\n')
if "zxfix: hwlock" not in s and old in s:
    s = s.replace(old, new, 1)
    open(p, "w", encoding="latin-1").write(s)
    print("patched spinlock.c: bypass busy hwlock wait (debug console build)")
else:
    print("WARN: spinlock.c anchor missing or already patched")

p = os.path.join(src, "arch/arm/mach-zx297520v3/include/mach/timex.h")
s = open(p, encoding="latin-1").read()
old = ("\twhile(((ioread32(base+ACK_REG)>>4) & 0xf) != (tmp & 0xf))\n"
       "\t{\n"
       "\t\tcnt = 10;\n"
       "\t\twhile(cnt--);\n"
       "\t}\n")
new = ("\t{ unsigned int zx_rg = 0;\n"
       "\twhile(((ioread32(base+ACK_REG)>>4) & 0xf) != (tmp & 0xf))\n"
       "\t{\n"
       "\t\tcnt = 10;\n"
       "\t\twhile(cnt--);\n"
       "\t\tif (++zx_rg > 20000) {\n"
       "\t\t\tprintk(KERN_INFO \"zxfix: timer refresh ACK timeout base=%p\\n\", base);\n"
       "\t\t\tbreak;\n"
       "\t\t}\n"
       "\t} }\n")
if "zxfix: timer refresh" not in s and s.count(old) == 3:
    s = s.replace(old, new)
    open(p, "w", encoding="latin-1").write(s)
    print("patched timex.h: bounded timer refresh ACK loops (debug console build)")
else:
    print("WARN: timex.h anchor count %d or already patched" % s.count(old))

# 6b) zxfix: ap_timer3 (32K clocksource) never acks REFRESH after RAM boot
#     -> its counter is frozen, ktime never advances, hrtimer/tick-scheduler
#     stops and msleep() never wakes.  Use the 26M ap_timer4 (same block,
#     working handshake) as clocksource instead.
if "SOURCE_CLK_PERSISTENT\t\t0" not in s:
    a = "#define SOURCE_CLK_PERSISTENT\t\t1\n"
    if s.count(a) == 1:
        s = s.replace(a, "#define SOURCE_CLK_PERSISTENT\t\t0 /* zxfix: 32K ap_timer3 frozen, use ap_timer4 */\n", 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched timex.h: clocksource -> zx29_ap_timer4 @ 3.25MHz (SOURCE_CLK_PERSISTENT 0)")
    else:
        print("WARN: timex.h SOURCE_CLK_PERSISTENT anchor count %d" % s.count(a))
else:
    print("WARN: timex.h SOURCE_CLK_PERSISTENT already 0")
PYEOF

python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 7g) dbg25 (all builds): the public source tree's spi_nor_ids table lacks the 8MB NOR
#     parts the stock kernel knows (UZ901 has a 0x5e5017 HS25LQ64A).  Add the
#     five extra entries decoded from the stock kernel's flash_info table so
#     spi-nor-dt probes OK and cmdline mtdparts (mtdblock4 rootfs) appear.
p = os.path.join(src, "drivers/mtd/spi-nor/spi-nor.c")
s = open(p, encoding="latin-1").read()
if "0x5e5017" not in s:
    a = '\t{"FM25M4AA", INFO(0xF84218, 0, 32 * 1024, 512, SPI_NOR_QUAD_READ)},\n\t{},\n'
    add = ('\t{"FM25M4AA", INFO(0xF84218, 0, 32 * 1024, 512, SPI_NOR_QUAD_READ)},\n'
           '\t/* zxfix dbg25: 8MB NOR ids taken from the stock kernel table */\n'
           '\t{"P25Q64SL", INFO(0x856017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
           '\t{"BY25FQ64EL", INFO(0x686017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
           '\t{"HS25LQ64A", INFO(0x5e5017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
           '\t{"XM25LU64C", INFO(0x164117, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
           '\t{"SK25LP128", INFO(0x257018, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
           '\t{},\n')
    if s.count(a) == 1:
        s = s.replace(a, add, 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched spi-nor.c: added 8MB NOR ids (0x5e5017 etc.)")
    else:
        print("WARN: spi-nor.c table anchor count %d" % s.count(a))
else:
    print("WARN: spi-nor.c already has 0x5e5017")
PYEOF

# 3b. optional RAM-boot debug console: printk -> RAM ring -> g_serial CDC-ACM
#     (enabled with DEBUG_USB_CONSOLE=1; see uz901_8m_debug.fragment)
# ---------------------------------------------------------------------------
if [ "${DEBUG_USB_CONSOLE:-0}" = "1" ]; then
echo "== applying USB boot-log console patches (DEBUG_USB_CONSOLE=1)"
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 1) new file: drivers/usb/gadget/zx_bootlog.c ------------------------------
bootlog_c = r'''/*
 * zx_bootlog.c - keep every printk() from early boot in a RAM ring buffer and
 * stream it out over the g_serial CDC-ACM port once a host opens /dev/ttyGS0.
 * Debug aid for the UZ901 (ZX297520V3) RAM-boot test: the stock console is
 * ttyS1 (1.8V UART pads) and no UART adapter is attached, so an early hang is
 * otherwise completely silent.
 */
#include <linux/kernel.h>
#include <linux/spinlock.h>
#include <linux/kthread.h>
#include <linux/delay.h>
#include <linux/sched.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/completion.h>
#include <asm/div64.h>
#include <linux/irqflags.h>

#define ZX_BOOTLOG_SIZE (128 * 1024)

static char zx_bootlog_ring[ZX_BOOTLOG_SIZE];
static unsigned int zx_bootlog_head;	/* total bytes ever added */
static unsigned int zx_bootlog_tail;	/* oldest byte still kept */
static unsigned int zx_bootlog_sent;	/* bytes already handed to USB */
static DEFINE_RAW_SPINLOCK(zx_bootlog_lock);

extern int zx_gs_console_room(void);
extern int zx_gs_console_write(const char *buf, int count);
extern unsigned int zx_gs_console_stat(int sel);

/* --- temporary beacon pulses on DWC2 DCTL.SDIS (0xf8700804) --- */
#define ZX_BL_DCTL	0xf8700804UL
static unsigned char zx_bl_done[24];
static inline unsigned long long zx_bl_cntpct(void)
{
	unsigned int lo, hi;

	asm volatile("mrrc p15, 0, %0, %1, c14" : "=r" (lo), "=r" (hi));
	return ((unsigned long long)hi << 32) | lo;
}
static unsigned int zx_bl_cntfrq(void)
{
	unsigned int v;

	asm volatile("mrc p15, 0, %0, c14, c0, 0" : "=r" (v));
	if (v == 0 || v > 200000000u)
		v = 26000000u;
	return v;
}
static void zx_bl_wait_ms(unsigned int ms)
{
	unsigned int freq = zx_bl_cntfrq();
	unsigned long long ticks = freq;
	unsigned long long t0;
	unsigned int guard = 0;

	do_div(ticks, 1000);
	ticks *= ms;
	t0 = zx_bl_cntpct();
	while (zx_bl_cntpct() - t0 < ticks) {
		if (++guard > 0x20000000u)
			break;
	}
}
static void zx_bl_pulse_ms(unsigned int off_ms)
{
	unsigned long f;
	u32 v;

	asm volatile("mrs %0, cpsr\n\tcpsid i" : "=r" (f) :: "memory");
	v = __raw_readl((void __iomem *)ZX_BL_DCTL);
	__raw_writel(v | (1u << 1), (void __iomem *)ZX_BL_DCTL);
	zx_bl_wait_ms(off_ms);
	v = __raw_readl((void __iomem *)ZX_BL_DCTL);
	__raw_writel(v & ~(1u << 1), (void __iomem *)ZX_BL_DCTL);
	zx_bl_wait_ms(450);
	asm volatile("msr cpsr_c, %0" :: "r" (f) : "memory");
}
void zx_bl_mark(int id)
{
	if (id >= 0 && id < 24 && !zx_bl_done[id]) {
		zx_bl_done[id] = 1;
		/* id is encoded in the detach length: 200ms + 150ms * id */
		zx_bl_pulse_ms(200u + 150u * (unsigned int)id);
	}
}
static DECLARE_COMPLETION(zx_bl_conn);
static volatile int zx_bl_connected;
void zx_bl_on_connect(void)
{
	zx_bl_connected = 1;
	complete(&zx_bl_conn);
}
static DECLARE_COMPLETION(zx_bl_host);
static volatile int zx_bl_host_ready;
void zx_bl_on_host_ready(void)
{
	if (!zx_bl_host_ready) {
		zx_bl_host_ready = 1;
		complete(&zx_bl_host);
	}
}
/* deferred marks: safe to call from UDC/IRQ context; drained by the kthread */
#define ZX_BL_QMAX 32
static volatile int zx_bl_qh, zx_bl_qt;
static volatile unsigned char zx_bl_q[ZX_BL_QMAX];
void zx_bl_mark_irq(int id)
{
	/* dbg16: all pulses disabled - detaches reset the host/gadget state and
	 * drop queued TX data.  Keep the symbol so call sites still link. */
	(void)id;
}

void zx_bootlog_add(const char *s, unsigned int n)
{
	unsigned long flags;
	unsigned int pos, first;

	if (!n)
		return;
	if (n > ZX_BOOTLOG_SIZE) {
		s += n - ZX_BOOTLOG_SIZE;
		n = ZX_BOOTLOG_SIZE;
	}
	raw_spin_lock_irqsave(&zx_bootlog_lock, flags);
	pos = zx_bootlog_head % ZX_BOOTLOG_SIZE;
	first = ZX_BOOTLOG_SIZE - pos;
	if (first > n)
		first = n;
	memcpy(zx_bootlog_ring + pos, s, first);
	if (n > first)
		memcpy(zx_bootlog_ring, s + first, n - first);
	zx_bootlog_head += n;
	if (zx_bootlog_head - zx_bootlog_tail > ZX_BOOTLOG_SIZE)
		zx_bootlog_tail = zx_bootlog_head - ZX_BOOTLOG_SIZE;
	raw_spin_unlock_irqrestore(&zx_bootlog_lock, flags);
}

static void zx_bootlog_copyout(unsigned int pos, char *dst, unsigned int n)
{
	unsigned int start = pos % ZX_BOOTLOG_SIZE;
	unsigned int first = ZX_BOOTLOG_SIZE - start;

	if (first > n)
		first = n;
	memcpy(dst, zx_bootlog_ring + start, first);
	if (n > first)
		memcpy(dst + first, zx_bootlog_ring, n - first);
}

static int zx_bootlog_thread(void *arg)
{
	char tmp[2048];
	unsigned long flags;
	unsigned int pos, n;
	int w;
	int iters = 0;
	int passes = 0;

	while (!kthread_should_stop()) {
		while (zx_bl_qh != zx_bl_qt) {
			zx_bl_qh = zx_bl_qh + 1;
			zx_bl_pulse_ms(300);
		}
		++iters;
		raw_spin_lock_irqsave(&zx_bootlog_lock, flags);
		if (zx_bootlog_sent < zx_bootlog_tail)
			zx_bootlog_sent = zx_bootlog_tail;
		pos = zx_bootlog_sent;
		n = zx_bootlog_head - pos;
		if (n > sizeof(tmp))
			n = sizeof(tmp);
		if (n)
			zx_bootlog_copyout(pos, tmp, n);
		raw_spin_unlock_irqrestore(&zx_bootlog_lock, flags);

		if (!zx_bl_connected) {
			wait_for_completion(&zx_bl_conn);
			continue;
		}
		if (!n) {
			/* end of ring: emit a status marker, then replay from tail.
			 * Early writes before the host opens the port may be lost,
			 * so keep replaying until the host has read the whole log. */
			char hb[256];
			int hn;

			passes++;
			if (zx_gs_console_room() > 0) {
				hn = snprintf(hb, sizeof(hb),
					"\nZXD1 p=%d it=%d head=%u tail=%u sent=%u ws=%u wa=%u da=%u sp=%u oc=%u wpe=%u pu=%u su=%u\n",
					passes, iters, zx_bootlog_head, zx_bootlog_tail,
					zx_bootlog_sent,
					zx_gs_console_stat(0), zx_gs_console_stat(1),
					zx_gs_console_stat(2), zx_gs_console_stat(3),
					zx_gs_console_stat(4), zx_gs_console_stat(5),
					zx_gs_console_stat(6), zx_gs_console_stat(7));
				if (hn > 0)
					zx_gs_console_write(hb, hn);
			}
			zx_bootlog_sent = zx_bootlog_tail;
			{
				int i;
				for (i = 0; i < 20; i++) { mdelay(1); yield(); }
			}
			continue;
		}
		if (zx_gs_console_room() <= 0) {
			int i;
			for (i = 0; i < 20; i++) { mdelay(1); yield(); }
			continue;
		}
		w = zx_gs_console_write(tmp, (int)n);
		if (w > 0) {
			raw_spin_lock_irqsave(&zx_bootlog_lock, flags);
			if (zx_bootlog_sent < pos + (unsigned int)w)
				zx_bootlog_sent = pos + (unsigned int)w;
			raw_spin_unlock_irqrestore(&zx_bootlog_lock, flags);
		} else {
			int i;
			for (i = 0; i < 20; i++) { mdelay(1); yield(); }
		}
	}
	return 0;
}

/* dbg24: keep the machine alive (IRQs on, scheduling) instead of halting so
 * the zxbootlog thread can still flush the ring to USB after panic/init_post. */
void zx_bootlog_park(const char *why)
{
	printk("ZXM park: %s\n", why);
	local_irq_enable();
	while (1) {
		msleep(500);
	}
}
EXPORT_SYMBOL(zx_bootlog_park);

static int __init zx_bootlog_init(void)
{
	struct task_struct *t;

	t = kthread_run(zx_bootlog_thread, NULL, "zxbootlog");
	if (IS_ERR(t))
		pr_err("zx_bootlog: kthread_run failed\n");
	return 0;
}
subsys_initcall(zx_bootlog_init); /* early: must start before a blocking device_initcall */
'''
p = os.path.join(src, "drivers/usb/gadget/zx_bootlog.c")
open(p, "w", encoding="utf-8", newline="\n").write(bootlog_c)
print("wrote drivers/usb/gadget/zx_bootlog.c")

# 1b) new file: drivers/usb/gadget/zx_dbg_acm.c -----------------------------
#     The vendor gadget/Makefile links g_android.o unconditionally and
#     android.c #includes composite.c/u_serial.c/f_acm.c into that single
#     object, so stock g_serial.o cannot be linked next to it (duplicate
#     symbols).  Instead register a plain CDC-ACM gadget (0525:a4a8) from
#     this small file, reusing the symbols android.o already exports, and
#     disable android.c's own module_init() (single composite per UDC).
dbg_acm_c = r'''/*
 * zx_dbg_acm.c - minimal CDC-ACM gadget for the RAM-boot debug console.
 * Reuses composite/u_serial/f_acm code compiled into android.o.
 */
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/utsname.h>
#include <linux/usb/composite.h>

#include "u_serial.h"
#include "gadget_chips.h"

#define ZX_GS_VENDOR_ID		0x0525	/* NetChip */
#define ZX_GS_CDC_PRODUCT_ID	0xa4a8	/* Linux-USB Serial Gadget as CDC-ACM */
#define ZX_GS_VERSION_NUM	0x2400

#define ZX_STRING_MANUFACTURER_IDX	0
#define ZX_STRING_PRODUCT_IDX		1
#define ZX_STRING_DESCRIPTION_IDX	2

static char zx_manufacturer[50];

static struct usb_string zx_strings_dev[] = {
	[ZX_STRING_MANUFACTURER_IDX].s = zx_manufacturer,
	[ZX_STRING_PRODUCT_IDX].s = "Gadget Serial v2.4",
	[ZX_STRING_DESCRIPTION_IDX].s = "CDC ACM config",
	{  }
};

static struct usb_gadget_strings zx_stringtab_dev = {
	.language = 0x0409,
	.strings = zx_strings_dev,
};

static struct usb_gadget_strings *zx_dev_strings[] = {
	&zx_stringtab_dev,
	NULL,
};

static struct usb_device_descriptor zx_device_desc = {
	.bLength = USB_DT_DEVICE_SIZE,
	.bDescriptorType = USB_DT_DEVICE,
	.bcdUSB = cpu_to_le16(0x0200),
	.bDeviceClass = USB_CLASS_COMM,
	.bDeviceSubClass = 0,
	.bDeviceProtocol = 0,
	.idVendor = cpu_to_le16(ZX_GS_VENDOR_ID),
	.idProduct = cpu_to_le16(ZX_GS_CDC_PRODUCT_ID),
	.bcdDevice = cpu_to_le16(ZX_GS_VERSION_NUM | 0x0099),
	.bNumConfigurations = 1,
};

static int __init zx_serial_bind_config(struct usb_configuration *c)
{
	return acm_bind_config(c, 0);
}

static struct usb_gadget *zx_gadget;

static struct usb_configuration zx_serial_config = {
	.label = "CDC ACM config",
	.bConfigurationValue = 2,
	.bmAttributes = USB_CONFIG_ATT_SELFPOWER,
};

static int __init zx_acm_bind(struct usb_composite_dev *cdev)
{
	int status;

	zx_gadget = cdev->gadget;
	status = gserial_setup(cdev->gadget, 1);
	if (status < 0)
		return status;

	snprintf(zx_manufacturer, sizeof zx_manufacturer, "%s %s with %s",
		 init_utsname()->sysname, init_utsname()->release,
		 cdev->gadget->name);

	status = usb_string_id(cdev);
	if (status < 0)
		goto fail;
	zx_strings_dev[ZX_STRING_MANUFACTURER_IDX].id = status;
	zx_device_desc.iManufacturer = status;

	status = usb_string_id(cdev);
	if (status < 0)
		goto fail;
	zx_strings_dev[ZX_STRING_PRODUCT_IDX].id = status;
	zx_device_desc.iProduct = status;

	status = usb_string_id(cdev);
	if (status < 0)
		goto fail;
	zx_strings_dev[ZX_STRING_DESCRIPTION_IDX].id = status;
	zx_serial_config.iConfiguration = status;

	if (gadget_is_otg(cdev->gadget))
		zx_serial_config.bmAttributes |= USB_CONFIG_ATT_WAKEUP;

	status = usb_add_config(cdev, &zx_serial_config,
				zx_serial_bind_config);
	if (status < 0)
		goto fail;

	pr_info("zx_dbg_acm: CDC-ACM gadget bound (%04x:%04x)\n",
		ZX_GS_VENDOR_ID, ZX_GS_CDC_PRODUCT_ID);
	return 0;

fail:
	gserial_cleanup();
	return status;
}

static struct usb_composite_driver zx_acm_driver = {
	.name = "g_serial",
	.dev = &zx_device_desc,
	.strings = zx_dev_strings,
	.max_speed = USB_SPEED_HIGH,
};

static int __init zx_acm_init(void)
{
	int ret;

	ret = usb_composite_probe(&zx_acm_driver, zx_acm_bind);
	if (ret) {
		pr_err("zx_dbg_acm: usb_composite_probe failed: %d\n", ret);
		return ret;
	}
	/* vendor udc-core leaves usb_gadget_connect() to the gadget driver
	 * (android.c does it in android_enable()); without this pullup the
	 * host never sees the device.
	 */
	if (zx_gadget) {
		ret = usb_gadget_connect(zx_gadget);
		pr_info("zx_dbg_acm: usb_gadget_connect -> %d\n", ret);
	}
	return 0;
}
module_init(zx_acm_init);
'''
p = os.path.join(src, "drivers/usb/gadget/zx_dbg_acm.c")
open(p, "w", encoding="utf-8", newline="\n").write(dbg_acm_c)
print("wrote drivers/usb/gadget/zx_dbg_acm.c")

# 2) drivers/usb/gadget/Makefile --------------------------------------------
p = os.path.join(src, "drivers/usb/gadget/Makefile")
s = open(p, encoding="latin-1", newline="").read()
anchor = "obj-y\t+= g_android.o\n"
add = ("obj-y\t+= g_android.o\n"
       "obj-y\t+= zx_bootlog.o\n"
       "obj-y\t+= zx_dbg_acm.o\n")
if "zx_dbg_acm.o" not in s and anchor in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched gadget/Makefile: zx_bootlog.o + zx_dbg_acm.o")
else:
    print("WARN: gadget/Makefile anchor missing or already patched")

# 2b) android.c: keep its symbols but do not let it claim the UDC ------------
p = os.path.join(src, "drivers/usb/gadget/android.c")
s = open(p, encoding="latin-1", newline="").read()
anchor = "static int __init init(void)\n{\n"
add = ("static int __init init(void)\n{\n"
       "\t/* zx_bootlog debug build: leave the UDC to zx_dbg_acm (CDC-ACM) */\n"
       "\treturn -ENODEV;\n")
if "leave the UDC to zx_dbg_acm" not in s and anchor in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched android.c: module_init disabled")
else:
    print("WARN: android.c anchor missing or already patched")

# 3) drivers/usb/gadget/u_serial.c: expose port 0 to the log streamer --------
p = os.path.join(src, "drivers/usb/gadget/u_serial.c")
s = open(p, encoding="latin-1", newline="").read()
anchor = "static int gs_put_char(struct tty_struct *tty, unsigned char ch)"
helpers = r'''/* ---- zx_bootlog: let the printk log streamer feed the CDC-ACM IN endpoint
 * directly.  Nobody opens /dev/ttyGS0 inside the kernel, so gs_open() never
 * runs and neither the write buffer nor the TX requests would exist. ---- */
extern void zx_bl_mark(int id);
extern void zx_bl_on_connect(void);
static int zx_gs_console_setup(struct gs_port *port)
{
	int ret;

	if (port->port_write_buf.buf_buf == NULL) {
		ret = gs_buf_alloc(&port->port_write_buf, WRITE_BUF_SIZE);
		if (ret)
			return ret;
	}
	if (list_empty(&port->write_pool)) {
		ret = gs_alloc_requests(port->port_usb->in, &port->write_pool,
					gs_write_complete, &port->write_allocated);
		if (ret)
			return ret;
	}
	return 0;
}

int zx_gs_console_room(void)
{
	struct gs_port *port;
	unsigned long flags;
	int room = 0;

	if (n_ports < 1 || !ports[0].port)
		return 0;
	port = ports[0].port;
	if (!port->port_usb || port->port_usb->suspend_state == 1)
		return 0;
	if (zx_gs_console_setup(port))
		return 0;
	spin_lock_irqsave(&port->port_lock, flags);
	if (port->port_usb && port->port_write_buf.buf_buf) {
		if (gs_buf_data_avail(&port->port_write_buf) > 0)
			gs_start_tx(port);
		room = (int)gs_buf_space_avail(&port->port_write_buf);
	}
	spin_unlock_irqrestore(&port->port_lock, flags);
	return room;
}
EXPORT_SYMBOL(zx_gs_console_room);

int zx_gs_console_write(const char *buf, int count)
{
	struct gs_port *port;
	unsigned long flags;
	int ret = -ENODEV;

	if (n_ports < 1 || !ports[0].port)
		return -ENODEV;
	port = ports[0].port;
	spin_lock_irqsave(&port->port_lock, flags);
	if (port->port_usb && port->port_usb->suspend_state != 1 &&
	    port->port_write_buf.buf_buf) {
		unsigned int room = gs_buf_space_avail(&port->port_write_buf);
		if (count > (int)room)
			count = (int)room;
		if (count > 0) {
			ret = (int)gs_buf_put(&port->port_write_buf, buf, (unsigned int)count);
			if (ret > 0)
				gs_start_tx(port);
		} else {
			ret = 0;
		}
	}
	spin_unlock_irqrestore(&port->port_lock, flags);
	return ret;
}
EXPORT_SYMBOL(zx_gs_console_write);

unsigned int zx_gs_console_stat(int sel)
{
	struct gs_port *port;
	unsigned long flags;
	unsigned int v = 0;

	if (n_ports < 1 || !ports[0].port)
		return 0xffffffffu;
	port = ports[0].port;
	spin_lock_irqsave(&port->port_lock, flags);
	switch (sel) {
	case 0: v = (unsigned int)port->write_started; break;
	case 1: v = (unsigned int)port->write_allocated; break;
	case 2: v = gs_buf_data_avail(&port->port_write_buf); break;
	case 3: v = gs_buf_space_avail(&port->port_write_buf); break;
	case 4: v = (unsigned int)port->open_count; break;
	case 5: v = list_empty(&port->write_pool) ? 1 : 0; break;
	case 6: v = port->port_usb ? 1 : 0; break;
	case 7: v = port->port_usb ? (unsigned int)port->port_usb->suspend_state : 0; break;
	default: v = 0; break;
	}
	spin_unlock_irqrestore(&port->port_lock, flags);
	return v;
}
EXPORT_SYMBOL(zx_gs_console_stat);

'''
if "zx_gs_console_write" not in s and anchor in s:
    s = s.replace(anchor, helpers + anchor, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched u_serial.c: zx_gs_console_room/write")
else:
    print("WARN: u_serial.c anchor missing or already patched")

# 4) kernel/printk.c: feed every formatted printk line into the ring ---------
p = os.path.join(src, "kernel/printk.c")
s = open(p, encoding="latin-1", newline="").read()
anchor = "#ifdef\tCONFIG_DEBUG_LL\n\tprintascii(printk_buf);\n#endif\n"
hook = ("\n#ifdef CONFIG_USB_GADGET\n"
        "\t{\n"
        "\t\textern void zx_bootlog_add(const char *s, unsigned int n);\n"
        "\t\tzx_bootlog_add(printk_buf, (unsigned int)printed_len);\n"
        "\t\t/* zxfix dbg23: ring-only printk.  Never enter the console path\n"
        "\t\t * (console_trylock_for_printk -> console_unlock -> UART write);\n"
        "\t\t * the debug build streams everything through the USB ring. */\n"
        "\t\tprintk_cpu = UINT_MAX;\n"
        "\t\traw_spin_unlock(&logbuf_lock);\n"
        "\t\tlockdep_on();\n"
        "\t\tlocal_irq_restore(flags);\n"
        "\t\treturn printed_len;\n"
        "\t}\n"
        "#endif\n")
if "zx_bootlog_add" not in s and anchor in s:
    s = s.replace(anchor, anchor + hook, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched kernel/printk.c: zx_bootlog_add hook")
else:
    print("WARN: kernel/printk.c anchor missing or already patched")

# 5) vendor g_serial build fixes: f_serial.c calls the *_ext helpers and
#    USB_DEBUG(), neither of which is declared for this tree ---------------
p = os.path.join(src, "drivers/usb/gadget/u_serial.h")
s = open(p, encoding="latin-1", newline="").read()
anchor = "void gserial_disconnect(struct gserial *);\n"
add = ("void gserial_disconnect(struct gserial *);\n"
       "void gserial_disconnect_ext(struct gserial *);\n"
       "void gserial_connect_ext(struct gserial *);\n")
if "gserial_connect_ext" not in s and anchor in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched u_serial.h: gserial_connect_ext/disconnect_ext prototypes")
else:
    print("WARN: u_serial.h anchor missing or already patched")

p = os.path.join(src, "drivers/usb/gadget/f_serial.c")
s = open(p, encoding="latin-1", newline="").read()
anchor = '#include "gadget_chips.h"\n'
add = ('#include "gadget_chips.h"\n'
       '\n'
       '#ifndef USB_DEBUG\n'
       '#define USB_DEBUG(fmt, args...)	usb_printk(fmt, ##args)\n'
       '#endif\n')
if "#ifndef USB_DEBUG" not in s and anchor in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched f_serial.c: USB_DEBUG fallback")
else:
    print("WARN: f_serial.c anchor missing or already patched")
PYEOF

python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 7a) f_acm.c: data-interface set_alt entered
p = os.path.join(src, "drivers/usb/gadget/f_acm.c")
s = open(p, encoding="latin-1").read()
if "zx_bl_mark_irq(12)" not in s:
    old = "\t} else if (intf == acm->data_id) {\n"
    new = old + "\t\t{ extern void zx_bl_mark_irq(int); zx_bl_mark_irq(12); }\n"
    if s.count(old) == 1:
        s = s.replace(old, new, 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched f_acm.c: mark12 data set_alt")
    else:
        print("WARN: f_acm.c data_id anchor count %d" % s.count(old))
else:
    print("WARN: f_acm.c already marked")

# 7a2) f_acm.c: signal when the host opened the ACM port
if "zx_bl_on_host_ready" not in s:
    a = '\t\tprintk("acm_complete_set_line_coding, datarate:%d, char:%d, parity:%d, databit:%d\\n", value->dwDTERate,  value->bCharFormat, value->bParityType, value->bDataBits);\n'
    if s.count(a) == 1:
        s = s.replace(a, a + "\t\t{ extern void zx_bl_on_host_ready(void); zx_bl_on_host_ready(); }\n", 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched f_acm.c: host-ready hook in line coding completion")
    else:
        print("WARN: f_acm.c line coding anchor count %d" % s.count(a))
    a = "\t\tacm->port_handshake_bits = w_value;\n"
    if s.count(a) == 1:
        s = s.replace(a, a + "\t\tif (w_value & 1) { extern void zx_bl_on_host_ready(void); zx_bl_on_host_ready(); }\n", 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched f_acm.c: host-ready hook in SET_CONTROL_LINE_STATE")
    else:
        print("WARN: f_acm.c handshake anchor count %d" % s.count(a))
else:
    print("WARN: f_acm.c host-ready already patched")

# 7b) u_serial.c gserial_connect: 7 entered, 9 no port, 10 in-ep enable fail, 8 port_usb set
p = os.path.join(src, "drivers/usb/gadget/u_serial.c")
s = open(p, encoding="latin-1").read()
if "zx_bl_mark_irq(7)" not in s:
    a = "int gserial_connect(struct gserial *gser, u8 *port_num)\n{\n"
    if s.count(a) == 1:
        s = s.replace(a, a + "\textern void zx_bl_mark_irq(int);\n\tzx_bl_mark_irq(7);\n", 1)
        a = "\tif(!port)\n\t\treturn -ENXIO;\t\n"
        if s.count(a) == 1:
            s = s.replace(a, "\tif(!port) { zx_bl_mark_irq(9); return -ENXIO; }\t\n", 1)
        else:
            print("WARN: u_serial no-port anchor count %d" % s.count(a))
        a = "\tstatus = usb_ep_enable(gser->in);\n\tif (status < 0)\n\t\treturn status;\n"
        if s.count(a) == 1:
            s = s.replace(a, "\tstatus = usb_ep_enable(gser->in);\n\tif (status < 0) { zx_bl_mark_irq(10); return status; }\n", 1)
        else:
            print("WARN: u_serial in-ep anchor count %d" % s.count(a))
        a = "\tport->port_usb = gser;\n"
        if s.count(a) == 1:
            s = s.replace(a, a + "\tzx_bl_mark_irq(8);\n\t{ extern void zx_bl_on_connect(void); zx_bl_on_connect(); }\n", 1)
        else:
            print("WARN: u_serial port_usb anchor count %d" % s.count(a))
        open(p, "w", encoding="latin-1").write(s)
        print("patched u_serial.c: gserial_connect marks 7/8/9/10")
    else:
        print("WARN: u_serial gserial_connect anchor count %d" % s.count(a))
else:
    print("WARN: u_serial gserial_connect already marked")
PYEOF

python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 7c) init/main.c: trace every initcall (address + return code) and the
#     kernel_init milestones so the last log line pinpoints a blocking initcall
p = os.path.join(src, "init/main.c")
s = open(p, encoding="latin-1").read()
if "ZXIC" not in s:
    a = "int __init_or_module do_one_initcall(initcall_t fn)\n{\n\tint count = preempt_count();\n\tint ret;\n\n"
    if s.count(a) == 1:
        s = s.replace(a, a + "\tprintk(\"ZXIC %p\\n\", fn);\n", 1)
        b = "\t\tret = fn();\n"
        if s.count(b) == 1:
            s = s.replace(b, b + "\tprintk(\"ZXIR %p %d\\n\", fn, ret);\n", 1)
        else:
            print("WARN: main.c fn() anchor count %d" % s.count(b))
        a2 = "\tdo_basic_setup();\n"
        if s.count(a2) == 1:
            s = s.replace(a2, a2 + "\tprintk(\"ZXM basic_setup_done\\n\");\n", 1)
        else:
            print("WARN: main.c do_basic_setup anchor count %d" % s.count(a2))
        a3 = "\tinit_post();\n"
        if s.count(a3) == 1:
            s = s.replace(a3, "\tprintk(\"ZXM entering init_post\\n\");\n" + a3, 1)
        else:
            print("WARN: main.c init_post anchor count %d" % s.count(a3))
        a4 = "\tfree_initmem();\n"
        if s.count(a4) == 1:
            s = s.replace(a4, a4 + "\tprintk(\"ZXM initmem_freed\\n\");\n", 1)
        else:
            print("WARN: main.c free_initmem anchor count %d" % s.count(a4))
        open(p, "w", encoding="latin-1").write(s)
        print("patched init/main.c: ZXIC/ZXIR initcall trace + ZXM markers")
    else:
        print("WARN: main.c do_one_initcall anchor count %d" % s.count(a))
else:
    print("WARN: main.c already has ZXIC")
PYEOF

python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 7d) dbg23: fine-grained marks around every sub-step of zx_pm_init so the
#     last ring line shows exactly which call stalls once printk no longer
#     goes through the UART console path.
p = os.path.join(src, "drivers/soc/zte/power/zx-pm.c")
s = open(p, encoding="latin-1").read()
if "ZXP enter " not in s:
    fns = ["zx_suspend_init();",
           "zx_pm_context_init();",
           "pm_init_l2_and_scu();",
           "pm_sram_init();",
           "pm_debug_init();",
           "zx_cpuidle_init();",
           "pm_uart_createtimer();",
           "idle_notifier_register(&zx_pm_pre__idle_nb);"]
    ok = True
    for fn in fns:
        name = fn.split("(")[0]
        if s.count(fn) != 1:
            print("WARN: zx-pm.c anchor %s count %d" % (fn, s.count(fn)))
            ok = False
            continue
        s = s.replace(fn,
                      'printk("ZXP enter %s\\n");\n\t%s\n\tprintk("ZXP done %s\\n");'
                      % (name, fn, name), 1)
    if ok:
        open(p, "w", encoding="latin-1", newline="").write(s)
        print("patched zx-pm.c: ZXP marks around zx_pm_init sub-steps")
else:
    print("WARN: zx-pm.c already has ZXP marks")

# 7e) dbg23: mark the per-cpu context loop in zx_pm_context_init
p = os.path.join(src, "drivers/soc/zte/power/zx-pm-context.c")
s = open(p, encoding="latin-1").read()
if "ZXP ctx " not in s:
    a = 'pr_info("[SLP] Power/PM_CONTEXT_INIT \\n");'
    if s.count(a) == 1:
        s = s.replace(a, a + "\n\tprintk(\"ZXP ctx wakeup_setup_begin\\n\");", 1)
    a2 = "\tpr_info(\"[SLP] Power/PM_CONTEXT_INIT END\\n\");"
    if s.count(a2) == 1:
        s = s.replace(a2, "\tprintk(\"ZXP ctx before_end_mark\\n\");\n" + a2, 1)
    if "ZXP ctx " in s:
        open(p, "w", encoding="latin-1", newline="").write(s)
        print("patched zx-pm-context.c: ZXP ctx marks")
    else:
        print("WARN: zx-pm-context.c anchors missing")
else:
    print("WARN: zx-pm-context.c already has ZXP marks")
PYEOF

python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

# 7f) dbg24: never let panic()/init_post halt the CPU - park with IRQs on so
#     the zxbootlog thread can keep streaming the ring over USB.
p = os.path.join(src, "init/main.c")
s = open(p, encoding="latin-1").read()
a = ('\tpanic("No init found.  Try passing init= option to kernel. "\n'
     '\t      "See Linux Documentation/init.txt for guidance.");\n')
if "zx_bootlog_park" not in s:
    if s.count(a) == 1:
        s = s.replace(a, '\tprintk("ZXM no_init_found: parking\\n");\n'
                         '\t{ extern void zx_bootlog_park(const char *); zx_bootlog_park("no_init_found"); }\n', 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched init/main.c: park instead of panic at end of init_post")
    else:
        print("WARN: main.c No-init panic anchor count %d" % s.count(a))
else:
    print("WARN: main.c already parks")

p = os.path.join(src, "kernel/panic.c")
s = open(p, encoding="latin-1").read()
a = "\tbust_spinlocks(0);\n"
if "zx_bootlog_park" not in s:
    if s.count(a) == 1:
        s = s.replace(a, a + '\t{ extern void zx_bootlog_park(const char *); zx_bootlog_park("panic"); }\n', 1)
        open(p, "w", encoding="latin-1").write(s)
        print("patched kernel/panic.c: park instead of halting")
    else:
        print("WARN: panic.c bust_spinlocks(0) anchor count %d" % s.count(a))
else:
    print("WARN: panic.c already parks")
PYEOF

fi

# ---------------------------------------------------------------------------
# 3c. optional early-boot USB pulse trace (BOOT_TRACE=1)
#     Each checkpoint calls zx_bt_pulse(): toggle DWC2 DCTL.SDIS (detach
#     700 ms / attach 3000 ms).  Count host detach events to learn the last
#     checkpoint reached without a UART.  All sites run at/after zx29_map_io.
# ---------------------------------------------------------------------------
if [ "${BOOT_TRACE:-0}" = "1" ]; then
  SRC="$SRC" bash "$HERE/boottrace.patch.sh"
fi

# ---------------------------------------------------------------------------
# 3d. watchdog: make zx_wdt_init() actually run
#     In the mainline tree drivers/cpps_init2/cpps_init2.c is empty unless
#     CONFIG_SINGLECORE=y and cpps_init2() is never called anyway, so
#     zx_softwdt_init()'s cpps_init2_register(zx_wdt_init) resolves to a weak
#     no-op stub.  The stock kernel Image contains the "cpps_init2 failed"
#     strings, i.e. stock did run it.  Without zx_wdt_init() there is no
#     /dev/zx_soft_wdt and no zx_wdt_thread refreshing the AP timeout, so the
#     M0/PS watchdog resets the AP ~30-60 s after userspace comes up (dbg30
#     cold boot: system fully boots, USB enumerates 19d2:0581 for ~20 s, then
#     reboots in a ~76 s loop, with no zx_wdt_thread in ps and no zx_soft_wdt
#     in /sys/class/misc).
#     zx_wdt_get_nv() reads NV through zOss_NvItemRead(), a weak stub that
#     returns 0 without filling the buffer; fall back to WDT_OFF instead of
#     failing the init when the value is neither WDT_ON nor WDT_OFF.
# ---------------------------------------------------------------------------
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]
p = os.path.join(src, "drivers/watchdog/zx_soft_wdt.c")
s = open(p, encoding="latin-1", newline="").read()
crlf = "\r\n" in s
if crlf:
    s = s.replace("\r\n", "\n")
orig = s

a = ('\t} else {\n'
     '\t\tprintk(KERN_ERR"[zx soft wdt]: g_wdt_nv=%x invalid !\\n", g_wdt_nv);\n'
     '\t\treturn -EINVAL;\n'
     '\t}\n')
b = ('\t} else {\n'
     '\t\t/* no cpko/NV implementation: default to WDT_OFF and continue */\n'
     '\t\tprintk(KERN_ERR"[zx soft wdt]: g_wdt_nv=%x invalid, default WDT_OFF\\n", g_wdt_nv);\n'
     '\t\tg_wdt_nv = WDT_OFF;\n'
     '\t\tzx_write_reg(WDT_NV_ADDR, WDT_OFF);\n'
     '\t}\n')
if a in s:
    s = s.replace(a, b, 1)
    print("patched zx_soft_wdt.c: tolerate missing NV (g_wdt_nv fallback)")
else:
    print("WARN: zx_soft_wdt.c g_wdt_nv invalid anchor not found")

a2 = ('static int __init zx_softwdt_init(void)\n'
      '{\n'
      '\t#ifdef CONFIG_ARCH_ZX297520V3_CAP\n'
      '\tzx_wdt_init();\n'
      '\t#else\n'
      '\tcpps_init2_register(zx_wdt_init);\n'
      '\t#endif\n'
      '\treturn 0;\n'
      '}\n')
b2 = ('static int __init zx_softwdt_init(void)\n'
      '{\n'
      '\t/* cpps_init2() is never invoked in the mainline tree: call directly */\n'
      '\treturn zx_wdt_init();\n'
      '}\n')
if a2 in s:
    s = s.replace(a2, b2, 1)
    print("patched zx_soft_wdt.c: call zx_wdt_init() from zx_softwdt_init()")
else:
    print("WARN: zx_soft_wdt.c zx_softwdt_init anchor not found")

if s != orig:
    if crlf:
        s = s.replace("\n", "\r\n")
    open(p, "w", encoding="latin-1", newline="").write(s)
PYEOF

# ---------------------------------------------------------------------------
# 3e. host LZMA encoder without EOS (LZMA SDK LzmaUtil built from source)
#     pack_cpuap.py must emit LZMA_ALONE streams with the real uncompressed
#     size and NO end-of-stream marker (see its docstring).  The SDK only
#     ships Windows binaries, so extract the SDK C sources and compile
#     LzmaUtil with the host gcc, pinning the props to the stock chunk
#     settings: dict 512 KiB (d19), lc3 lp0 pb2, fb128, BT4, algo=1,
#     writeEndMark=0, single thread.
# ---------------------------------------------------------------------------
LZMA_EXE="${LZMA_SDK_EXE:-}"
if [ -z "$LZMA_EXE" ] || [ ! -x "$LZMA_EXE" ]; then
  LZMA_EXE="$WORK/lzma-sdk/lzma"
fi
if [ ! -x "$LZMA_EXE" ]; then
  echo "== building Linux LZMA SDK encoder (no-EOS LZMA_ALONE)"
  mkdir -p "$WORK/lzma-sdk"
  if [ ! -f "$WORK/lzma-sdk/lzma2501.7z" ]; then
    curl -fsSL --retry 3 -o "$WORK/lzma-sdk/lzma2501.7z" https://www.7-zip.org/a/lzma2501.7z
  fi
  if command -v 7zz >/dev/null 2>&1; then
    SEVENZ=$(command -v 7zz)
  elif command -v 7z >/dev/null 2>&1; then
    SEVENZ=$(command -v 7z)
  else
    if [ ! -x "$WORK/lzma-sdk/7zz" ]; then
      curl -fsSL --retry 3 -o "$WORK/lzma-sdk/7zz.tar.xz" https://www.7-zip.org/a/7z2501-linux-x64.tar.xz
      tar -xJf "$WORK/lzma-sdk/7zz.tar.xz" -C "$WORK/lzma-sdk"
    fi
    SEVENZ="$WORK/lzma-sdk/7zz"
  fi
  rm -rf "$WORK/lzma-sdk/sdk"
  "$SEVENZ" x -y -o"$WORK/lzma-sdk/sdk" "$WORK/lzma-sdk/lzma2501.7z" \
      'C/Util/Lzma/LzmaUtil.c' 'C/Util/Lzma/Precomp.h' 'C/*.c' 'C/*.h' >/dev/null
  # 7zz preserves the archive's read-only attribute -> make the tree writable before patching
  chmod -R u+w "$WORK/lzma-sdk/sdk"
  python3 - "$WORK/lzma-sdk/sdk/C/Util/Lzma/LzmaUtil.c" <<'PYEOF'
import sys
p = sys.argv[1]
s = open(p).read()
a = "  LzmaEncProps_Init(&props);\n  res = LzmaEnc_SetProps(enc, &props);"
b = ("  LzmaEncProps_Init(&props);\n"
     "  props.dictSize = (1 << 19);\n"
     "  props.lc = 3; props.lp = 0; props.pb = 2;\n"
     "  props.algo = 1; props.fb = 128; props.btMode = 1;\n"
     "  props.numHashBytes = 4; props.writeEndMark = 0;\n"
     "  props.numThreads = 1;\n"
     "  res = LzmaEnc_SetProps(enc, &props);")
assert a in s, "LzmaUtil.c anchor not found"
s = s.replace(a, b, 1)
open(p, "w").write(s)
print("patched LzmaUtil.c: dict=512K lc3 lp0 pb2 fb128 bt4 writeEndMark=0")
PYEOF
  C="$WORK/lzma-sdk/sdk/C"
  gcc -O2 -DNDEBUG -D_REENTRANT -D_FILE_OFFSET_BITS=64 -D_LARGEFILE_SOURCE \
      -o "$LZMA_EXE" \
      "$C/Util/Lzma/LzmaUtil.c" "$C/7zFile.c" "$C/7zStream.c" "$C/Alloc.c" \
      "$C/CpuArch.c" "$C/LzFind.c" "$C/LzFindMt.c" "$C/LzFindOpt.c" \
      "$C/LzmaDec.c" "$C/LzmaEnc.c" "$C/Threads.c" -lpthread
  ls -l "$LZMA_EXE"
fi
export LZMA_SDK_EXE="$LZMA_EXE"

# ---------------------------------------------------------------------------
# 4. configuration
# ---------------------------------------------------------------------------
echo "== configuring"
cd "$SRC"
make ARCH=arm zx297510ufi_defconfig >/dev/null
scripts/kconfig/merge_config.sh -m .config "$HERE/uz901_8m.fragment" > "$OUT/merge.log" 2>&1 || true
if [ "${DEBUG_USB_CONSOLE:-0}" = "1" ]; then
  scripts/kconfig/merge_config.sh -m .config "$HERE/uz901_8m_debug.fragment" >> "$OUT/merge.log" 2>&1 || true
fi
yes "" | make ARCH=arm oldconfig > "$OUT/oldconfig.log" 2>&1 || true
cp .config "$OUT/config"
grep -E '^CONFIG_(ARCH_ZX297520V3|PREEMPT_RT_FULL|SWAP|MIN_8M_VERSION|MODULES|USB_G_SERIAL|USB_GADGET|USB_GADGET_NONE|USB_NONE)=' .config || true
if ! grep -q '^CONFIG_ARCH_ZX297520V3=y' .config; then
  echo "ERROR: ARCH_ZX297520V3 not selected after merge" >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# 5. build (with automatic weak stubs for unresolved modem symbols)
# ---------------------------------------------------------------------------
echo "== building"
: > "$OUT/undefined.log"
for attempt in 1 2 3 4 5 6 7 8; do
  echo "-- attempt $attempt"
  if make ARCH=arm CROSS_COMPILE=$CROSS -j"$JOBS" Image > "$OUT/build.log" 2>&1; then
    echo "build ok on attempt $attempt"
    break
  fi
  added=$(python3 "$HERE/autostub.py" "$OUT/build.log" "$SRC/drivers/misc/cpko_stub.c" | tee /dev/stderr | sed -n 's/^autostub-count=//p')
  if [ "${added:-0}" = "0" ]; then
    echo "ERROR: build failed and no undefined symbols could be stubbed" >&2
    tail -60 "$OUT/build.log" >&2
    exit 1
  fi
  if [ "$attempt" = "8" ]; then
    echo "ERROR: too many stub iterations" >&2
    exit 1
  fi
done
ls -l arch/arm/boot/Image
cp -f System.map "$OUT/System.map" 2>/dev/null || true

# ---------------------------------------------------------------------------
# 6. package
# ---------------------------------------------------------------------------
echo "== packaging"
cp arch/arm/boot/Image "$OUT/Image"
IMG_NAME="Linux-3.4.110-rt140"
if [ "${DEBUG_USB_CONSOLE:-0}" = "1" ]; then IMG_NAME="Linux-3.4.110-rt140-dbg"; fi
set +e
python3 "$HERE/pack_cpuap.py" --image "$OUT/Image" --hdr "$HERE/cpuap_hdr_384.bin" \
        --out "$OUT" --name "$IMG_NAME" --lzma-exe "$LZMA_SDK_EXE" | tee "$OUT/package_stdout.txt"
rc=${PIPESTATUS[0]}
set -e

# extra provenance
{
  echo "kernel version : $(make -s ARCH=arm kernelversion 2>/dev/null || echo 3.4.110)"
  echo "localversion   : $(cat localversion-rt 2>/dev/null || true)"
  echo "debug console  : ${DEBUG_USB_CONSOLE:-0} (uImage name $IMG_NAME)"
  echo "boot trace     : ${BOOT_TRACE:-0} (USB SDIS pulse markers)"
  echo "gcc            : $(arm-linux-gnueabi-gcc --version | head -1)"
  echo "config         : $OUT/config"
  echo "uImage sha256  : $(sha256sum "$OUT/uImage" | cut -d' ' -f1)"
  echo "Image sha256   : $(sha256sum "$OUT/Image" | cut -d' ' -f1)"
} > "$OUT/provenance.txt"
cat "$OUT/provenance.txt"

exit $rc
