#!/usr/bin/env bash
# build-uboot-stock.sh - rebuild the ZTE vendor U-Boot (2011.09, ZX297520V3
# UFI_MINI / 8MB 32K-sector NOR) from the public source tree, with the AP
# image signature check disabled, and package it in the flash layout used by
# the stock zloader:
#   [384-byte header area (zeros for unsigned)][64B uImage (name ZX297520,
#    load/ep 0x21ef0000)][gzip-compressed U-Boot stub (compress/head.S)]
# padded to the 160KB "uboot" partition (0x28000 bytes).
#
# NOTE: the stock zloader itself also verifies the U-Boot image signature when
# efuse secure_flag/puk_hash are programmed (they are on UZ901).  That check is
# bypassed separately by patching the zloader binary (see docs).
set -euo pipefail
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK=${WORK:-$PWD/uboot-stock-work}
OUT=${OUT:-$PWD/out-uboot-stock}
JOBS=${JOBS:-$(nproc)}
CROSS=${CROSS:-arm-linux-gnueabi-}
SRC_URL=${SRC_URL:-https://github.com/zx297520v3-mainline/u-boot/archive/refs/heads/master.tar.gz}
mkdir -p "$WORK" "$OUT"

# --- cross toolchain: same gcc 4.9.2 arm-linux-gnueabi as build-kernel.sh ---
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
if [ "${SKIP_TC:-0}" != "1" ]; then
  echo "== installing gcc 4.9.2 arm-linux-gnueabi cross toolchain"
  mkdir -p "$WORK/debs"
  for url in "${TC_DEBS[@]}"; do
    f="$WORK/debs/$(basename "$url")"
    [ -s "$f" ] || curl -fsSL --retry 3 -o "$f" "$url"
  done
  if ! ls /usr/lib/x86_64-linux-gnu/libmpc.so.3 >/dev/null 2>&1; then
    sudo apt-get update -qq && sudo apt-get install -y -qq libmpc3
  fi
  for f in "$WORK"/debs/*.deb; do sudo dpkg -x "$f" /; done
  sudo ln -sf /usr/bin/arm-linux-gnueabi-gcc-4.9 /usr/bin/arm-linux-gnueabi-gcc
  sudo ln -sf /usr/bin/arm-linux-gnueabi-cpp-4.9 /usr/bin/arm-linux-gnueabi-cpp
  arm-linux-gnueabi-gcc --version | head -1
fi

# --- source -----------------------------------------------------------------
SRC=$WORK/src
if [ ! -f "$SRC/Makefile" ]; then
  echo "== downloading $SRC_URL"
  rm -rf "$SRC" "$WORK/master.tar.gz" "$WORK/u-boot-master"
  curl -fsSL --retry 3 -o "$WORK/master.tar.gz" "$SRC_URL"
  tar -xzf "$WORK/master.tar.gz" -C "$WORK"
  mv "$WORK/u-boot-master" "$SRC"
fi
echo "== source ready: $SRC ($(find "$SRC" -type f | wc -l) files)"
chmod +x "$SRC/mkconfig" "$SRC/mksdk" 2>/dev/null || true
find "$SRC" -type f \( -name '*.sh' -o -name 'make-asm-offsets' -o -name 'setlocalversion' \) -exec chmod +x {} + 2>/dev/null || true
# headers that the vendor built from an out-of-tree "pub" directory (not in
# the public repo): dma_cfg.h is only included by configs/peripheral; pub_flags.h
# is included by load.c (the FOTA enums come from <boot_mode.h>).
cat > "$SRC/include/dma_cfg.h" <<'HDR'
#ifndef _DMA_CFG_H
#define _DMA_CFG_H
#define CPU_SHIFT 0
#define DMA_MEM_BASE 0
#define DMA_MEM_SIZE 0x00100000
#define DMA_RAM_SIZE (DMA_MEM_SIZE)
#define DMA_RAM_FOR_EDCP_ADDR_BASE (DMA_MEM_BASE)
#define DMA_RAM_FOR_EDCP_SIZE 0x10000
#define DMA_RAM_FOR_UART_ADDR_BASE (DMA_RAM_FOR_EDCP_ADDR_BASE + DMA_RAM_FOR_EDCP_SIZE)
#define DMA_RAM_FOR_UART_SIZE 0x10000
#define DMA_RAM_FOR_USB_ADDR_BASE (DMA_MEM_BASE + 0x80000)
#define DMA_RAM_FOR_USB_SIZE 0x80000
/* compatibility aliases used by arch/arm/lib/bootm.c + include/watchdog.h */
#define IRAM1_BASE_ADDR 0x82002400UL
#define IRAM_BASE_ADDR_OS_STATISTIC 0x82004C00UL
#define IRAM_BASE_LEN_OS_STATISTIC 0x800UL
/* boot-mode handoff words written by the stock zloader right before it jumps
 * to U-Boot (found by disassembling zloader.bin: main at 0x100342 stores
 * CFG_ZLOAD_MODE 0x12345678 to 0x82002bc4, 0x10155a stores CFG_START_MODE_NOR
 * 0x55555555 to 0x82002bc8).  Referenced by drivers/misc/boot_mode.c. */
#define CFG_BOOT_MODE_SAVE_ADDR_FOR_UBOOT   0x82002bc4UL
#define CFG_BOOT_MODE_START_MODE_FOR_UBOOT  0x82002bc8UL
/* IRAM layout shared with the stock kernel (arch/arm/mach-zx297520v3/include/
 * mach/iomap.h: ZX29_IRAM0_PHYS 0x82000000).  CFG_SECURE_PUK_ADDR is where
 * U-Boot leaves the 256-byte RSA-1024 pubkey for the kernel (kernel reads it
 * as SECURE_PUK_BASE = IRAM0 + 0x2ccc); M0_IMAGE_READY_FLAG_ADDR is the
 * handoff word polled by the M0 loader (IRAM0 + 0x2df4). */
#define CFG_SECURE_PUK_ADDR                 0x82002CCCUL
#define M0_IMAGE_READY_FLAG_ADDR            0x82002DF4UL
#define POWERON_TYPE_ADDR                   0x82002CC0UL
#define MMC_FLAG_ADDR                       0x82002E00UL  /* WDT_IRAM_BASE + 0x34 */
#define BOOT_FLAG_ADDR                      0x82002DF8UL  /* M0_READY + 4 */
#define EXCEPT_FLAG_ADDR                    0x82002DFCUL
/* WDT IRAM flag block (drivers/watchdog/zx_soft_wdt.c in the kernel):
 * WDT_IRAM_BASE = SECURE_PUK_BASE + 0x100 */
#define WDT_IRAM_BASE                       0x82002DCCUL
#define WDT_NV_ADDR                         0x82002DCCUL
#define WDT_GLOBAL_COUNT_ADDR               0x82002DD0UL
#define WDT_PS_TIMEOUT_ADDR                 0x82002DD4UL
#define WDT_AP_TIMEOUT_ADDR                 0x82002DD8UL
#define WDT_PHY_TIMEOUT_ADDR                0x82002DDCUL
#define WDT_M0_SWITCH_ADDR                  0x82002DE0UL
#define WDT_PS_SWITCH_ADDR                  0x82002DE4UL
#define WDT_AP_SWITCH_ADDR                  0x82002DE8UL
#define WDT_PHY_SWITCH_ADDR                 0x82002DECUL
#define FB_REGSTER_FLAG_ADDR                0x82002DF0UL
#endif
HDR
cat > "$SRC/include/pub_flags.h" <<'HDR'
#ifndef __PUB_FLAGS_H__
#define __PUB_FLAGS_H__
/* vendor out-of-tree header was missing from the public repo: minimal
 * reconstruction of the FOTA/flags structs used by load.c / cmd_compat_write.c.
 * (The flags partition does not exist on UZ901; only need to compile+link.) */
#include <boot_mode.h>
#ifndef IMG_NAME_LEN
#define IMG_NAME_LEN 16
#endif
#ifndef IMG_NUM_MAX
#define IMG_NUM_MAX 15
#endif
typedef struct {
    unsigned char name[IMG_NAME_LEN];
    unsigned int size_a;
    unsigned int size_b;
} T_IMG_SIZE;
typedef struct {
    unsigned int magic_start;
    unsigned int ota_system;
    unsigned int sync_system;
    T_IMG_SIZE img_size[IMG_NUM_MAX];
    unsigned int crc32;
    unsigned int crc32_1;
    unsigned int magic_end;
} T_FLAGS_INFO;
#endif
HDR

# --- patches ----------------------------------------------------------------
python3 - "$SRC" <<'PYEOF'
import os, re, sys
src = sys.argv[1]

# 1) Makefile: use host gzip in the compressed U-Boot step instead of the
#    vendor's absolute minigzip path
p = os.path.join(src, "Makefile")
s = open(p, encoding="latin-1").read()
s2 = re.sub(r"^GZIP\s*=.*$", "GZIP                       = gzip -c", s, count=1, flags=re.M)
assert s2 != s, "GZIP line not found"
# The Ubuntu gcc/binutils driver emits a .note.gnu.build-id section by default;
# compressed.ld does not place it, so ld puts it *before* .text and the stub
# would start with a 64-byte ELF note instead of the ARM entry instructions.
if "--build-id=none" not in s2:
    s2, n = re.subn(r"^(COMPRESSED_LDFLAG\s*=.*)$", r"\1 -Wl,--build-id=none", s2, count=1, flags=re.M)
    assert n == 1, "COMPRESSED_LDFLAG line not found"
open(p, "w", encoding="latin-1").write(s2)
print("patched Makefile: GZIP = gzip -c, COMPRESSED_LDFLAG += --build-id=none")

# 2) spi-nor.c: add the 8MB 32K-sector NOR ids that the UZ901 flashes use
#    (same list the stock kernel / stock U-Boot supports)
p = os.path.join(src, "drivers/mtd/spi-nor/spi-nor.c")
s = open(p, encoding="latin-1").read()
anchor = '\t{"FM25M4AA", INFO(0xF84218, 0, 32 * 1024, 512, SPI_NOR_QUAD_READ)},\n\t{},\n'
add = ('\t{"FM25M4AA", INFO(0xF84218, 0, 32 * 1024, 512, SPI_NOR_QUAD_READ)},\n'
       '\t{"P25Q64SL", INFO(0x856017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
       '\t{"BY25FQ64EL", INFO(0x686017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
       '\t{"HS25LQ64A", INFO(0x5e5017, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
       '\t{"XM25LU64C", INFO(0x164117, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
       '\t{"SK25LP128", INFO(0x257018, 0, 32 * 1024, 256, SPI_NOR_QUAD_READ)},\n'
       '\t{},\n')
assert s.count(anchor) == 1, "spi-nor 32K table anchor count %d" % s.count(anchor)
if "HS25LQ64A" not in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="latin-1").write(s)
    print("patched spi-nor.c: +5 8MB NOR ids")
else:
    print("spi-nor.c already has ids")

# 2b) include/config_defaults.h: drop the leftover default "VEHICLE_DC" board
#     define so the UFI_MINI variant actually compiles (the vehicle branch
#     references CAP-only macros/headers that are absent from this tree).
p = os.path.join(src, "include/config_defaults.h")
s = open(p, encoding="latin-1").read()
if "\n#define CONFIG_ZX297520V3E_VEHICLE_DC\n" in s:
    s = s.replace("\n#define CONFIG_ZX297520V3E_VEHICLE_DC\n", "\n/* removed: CONFIG_ZX297520V3E_VEHICLE_DC (UFI_MINI build) */\n", 1)
    open(p, "w", encoding="latin-1").write(s)
    print("patched config_defaults.h: removed default CONFIG_ZX297520V3E_VEHICLE_DC")
else:
    print("config_defaults.h: VEHICLE_DC default not present")

# 3) efuse.c: skip secure_verify for the AP kernel image path (flags all 0).
#    zsp/m0/rootfs verify calls set their flag before calling and stay intact.
p = os.path.join(src, "drivers/efuse/efuse.c")
s = open(p, encoding="latin-1").read()
anchor = "u8 secure_verify(u32 addr)\n{\n"
if "zxfix: skip AP image verify" not in s:
    assert s.count(anchor) == 1, "secure_verify anchor count %d" % s.count(anchor)
    ins = (anchor +
           "\textern int rootfs_flag, m0_flag, zsp_flag;\n"
           "\t/* zxfix: skip AP image verify (unsigned self-built kernel) */\n"
           "\tif (!rootfs_flag && !m0_flag && !zsp_flag)\n"
           "\t\treturn 0;\n")
    s = s.replace(anchor, ins, 1)
    open(p, "w", encoding="latin-1").write(s)
    print("patched efuse.c: secure_verify bypass for AP image")
else:
    print("efuse.c already patched")
PYEOF

# --- configure --------------------------------------------------------------
cd "$SRC"
echo "== configuring (zx297520v3_boot_config)"
if ! make ARCH=arm CROSS_COMPILE=$CROSS zx297520v3_boot_config 2>&1 | tee "$OUT/defconfig.log"; then
  echo "ERROR: zx297520v3_boot_config failed" >&2
  exit 1
fi
python3 - <<'PYEOF'
p = "include/config.h"
s = open(p, encoding="latin-1").read()
defs = ("#define CONFIG_ZX297520V3E_UFI_MINI 1\n"
        "#define CONFIG_ZX297520V3_UFI_MINI_32K_NOR 1\n"
        "#define CONFIG_ZX297520V3E_NOR_FLASH 1\n"
        "#define CONFIG_ZX297520V3E_JFFS2_COMPRESS 1\n")
if "CONFIG_ZX297520V3E_UFI_MINI" not in s:
    marker = "#include <configs/zx297520v3.h>"
    assert marker in s
    s = s.replace(marker, defs + marker, 1)
    open(p, "w", encoding="latin-1").write(s)
    print("patched include/config.h: UFI_MINI + 32K_NOR + NOR_FLASH + JFFS2_COMPRESS")
else:
    print("include/config.h already patched")
PYEOF
cat include/config.h > "$OUT/config.h"

# make: clear stale config.tmp duplicates from previous runs
echo "== building objects (platform)"
if ! make ARCH=arm CROSS_COMPILE=$CROSS -j"$JOBS" platform > "$OUT/build.log" 2>&1; then
  echo "ERROR: U-Boot platform build failed; tail of build.log:" >&2
  tail -60 "$OUT/build.log" >&2
  exit 1
fi
echo "== linking + compressed bin (u-boot.bin)"
if ! make ARCH=arm CROSS_COMPILE=$CROSS -j"$JOBS" u-boot.bin >> "$OUT/build.log" 2>&1; then
  echo "ERROR: U-Boot image build failed; tail of build.log:" >&2
  tail -60 "$OUT/build.log" >&2
  exit 1
fi
ls -l u-boot.bin compressed_bin/compressed.bin compressed_bin/compressed.gz
# System.map is not a dependency of u-boot.bin; build it separately (optional)
make ARCH=arm CROSS_COMPILE=$CROSS System.map >> "$OUT/build.log" 2>&1 || true
ls -l System.map 2>/dev/null || echo "System.map not generated (non-fatal)"

# --- sanity: compressed stub must start with the ARM nop sled, not ELF notes ---
python3 -c 'import sys; d=open("compressed_bin/compressed.bin","rb").read(); assert d[:4]==bytes.fromhex("0000a0e1"), "compressed.bin bad head: "+d[:16].hex(); print("compressed.bin starts with ARM stub ok, len", len(d))'

# --- package flash image ----------------------------------------------------
cp -f u-boot.bin "$OUT/u-boot.bin"
cp -f compressed_bin/compressed.bin "$OUT/compressed.bin"
cp -f compressed_bin/compressed.gz "$OUT/compressed.gz"
cp -f System.map "$OUT/System.map" 2>/dev/null || true
cp -f u-boot.map "$OUT/u-boot.map" 2>/dev/null || true

python3 - "$OUT" <<'PYEOF'
import os, struct, sys, time, zlib
out = sys.argv[1]
payload = open(os.path.join(out, "compressed.bin"), "rb").read()
hdr = bytearray(struct.pack(
    ">IIIIIII4B", 0x27051956, 0, int(time.time()), len(payload),
    0x21ef0000, 0x21ef0000, zlib.crc32(payload) & 0xffffffff,
    17, 2, 2, 0))
hdr += b"ZX297520".ljust(32, b"\0")
assert len(hdr) == 64
struct.pack_into(">I", hdr, 4, zlib.crc32(bytes(hdr)) & 0xffffffff)
img = bytearray(b"\0" * 384)
img += bytes(hdr)
img += payload
PART = 0x28000
if len(img) > PART:
    raise SystemExit("ERROR: uboot image %d > partition %d" % (len(img), PART))
img += b"\xff" * (PART - len(img))
open(os.path.join(out, "uboot_flash.bin"), "wb").write(bytes(img))
print("uboot_flash.bin: %d bytes (uImage size=%d, name ZX297520, load 0x21ef0000)" % (len(img), len(payload)))
PYEOF

{
  echo "source        : $SRC_URL"
  echo "toolchain     : $(arm-linux-gnueabi-gcc --version | head -1)"
  echo "u-boot.bin    : $(stat -c%s "$OUT/u-boot.bin") bytes sha256=$(sha256sum "$OUT/u-boot.bin" | cut -d' ' -f1)"
  echo "compressed.bin: $(stat -c%s "$OUT/compressed.bin") bytes sha256=$(sha256sum "$OUT/compressed.bin" | cut -d' ' -f1)"
  echo "uboot_flash   : $(stat -c%s "$OUT/uboot_flash.bin") bytes sha256=$(sha256sum "$OUT/uboot_flash.bin" | cut -d' ' -f1)"
  echo "System.map    : $(stat -c%s "$OUT/System.map" 2>/dev/null || echo none)"
} > "$OUT/provenance.txt"
cat "$OUT/provenance.txt"
