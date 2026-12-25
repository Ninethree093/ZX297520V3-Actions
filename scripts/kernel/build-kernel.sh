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

# ---------------------------------------------------------------------------
# 4. configuration
# ---------------------------------------------------------------------------
echo "== configuring"
cd "$SRC"
make ARCH=arm zx297510ufi_defconfig >/dev/null
scripts/kconfig/merge_config.sh -m .config "$HERE/uz901_8m.fragment" > "$OUT/merge.log" 2>&1 || true
yes "" | make ARCH=arm oldconfig > "$OUT/oldconfig.log" 2>&1 || true
cp .config "$OUT/config"
grep -E '^CONFIG_(ARCH_ZX297520V3|PREEMPT_RT_FULL|SWAP|MIN_8M_VERSION|MODULES)=' .config || true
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

# ---------------------------------------------------------------------------
# 6. package
# ---------------------------------------------------------------------------
echo "== packaging"
cp arch/arm/boot/Image "$OUT/Image"
set +e
python3 "$HERE/pack_cpuap.py" --image "$OUT/Image" --hdr "$HERE/cpuap_hdr_384.bin" \
        --out "$OUT" --name "Linux-3.4.110-rt140" | tee "$OUT/package_stdout.txt"
rc=${PIPESTATUS[0]}
set -e

# extra provenance
{
  echo "kernel version : $(make -s ARCH=arm kernelversion 2>/dev/null || echo 3.4.110)"
  echo "localversion   : $(cat localversion-rt 2>/dev/null || true)"
  echo "gcc            : $(arm-linux-gnueabi-gcc --version | head -1)"
  echo "config         : $OUT/config"
  echo "uImage sha256  : $(sha256sum "$OUT/uImage" | cut -d' ' -f1)"
  echo "Image sha256   : $(sha256sum "$OUT/Image" | cut -d' ' -f1)"
} > "$OUT/provenance.txt"
cat "$OUT/provenance.txt"

exit $rc
