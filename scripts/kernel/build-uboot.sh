#!/usr/bin/env bash
# build-uboot.sh - build mainline U-Boot for ZX297520V3 as a RAM-boot test stage2
#
# Purpose: boot our self-built vendor 3.4 kernel on a UZ901 WITHOUT touching
# flash.  The U-Boot binary is loaded into DDR by openloader (stage1) via the
# USB BootROM download protocol (see scripts/zx_rescue.py ramboot --stage2),
# then exposes a CDC-ACM console on USB (Windows usbser.sys, no driver needed).
# Over that console we send the kernel with `loady` (ymodem) and run `bootm`.
#
# UZ901 specifics vs upstream zx297520v3_defconfig (written for 128MB MF920U):
#   * CONFIG_TEXT_BASE 0x27EF0000 -> 0x21DF0000 (top of 32MB DDR, same as the
#     proven uboot_failsafe stage2 address used by zx_rescue.py)
#   * DTS memory 0x8000000 (128MB) -> 0x2000000 (32MB), so relocation/LMB stay
#     inside the UZ901's 32MB DDR
#   * console on USB ACM (stdin/stdout/stderr=usbacm) + CONFIG_CONSOLE_MUX,
#     CMD_LOADB (provides loady/ymodem)
#   * ATAG boot support (vendor 3.4 kernel is pre-DT: MACHINE_START, atag_offset
#     0x100): SUPPORT_PASSING_ATAGS + SETUP_MEMORY_TAGS + CMDLINE_TAG, machid
#     7523 (MACH_TYPE_ZX297520V3) and stock bootargs in the default env
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT:-$PWD/out-uboot}"
WORK="${WORK:-$PWD/uboot-work}"
SRC_URL="${SRC_URL:-https://github.com/zx297520v3-mainline/u-boot-mainline.git}"
TEXT_BASE="${TEXT_BASE:-0x21DF0000}"
RAM_SIZE="${RAM_SIZE:-0x2000000}"
# vendor kernel uImage entry is 0x20448000; stock load.c sets
# bi_boot_params = (entry - 0x8000) + 0x100 -> ATAGs at 0x20440100
ATAG_ADDR="${ATAG_ADDR:-0x20440100}"
CROSS="${CROSS:-arm-none-eabi-}"

mkdir -p "$OUT" "$WORK"
if [ ! -d "$WORK/src/.git" ]; then
  echo "== cloning $SRC_URL"
  rm -rf "$WORK/src"
  git clone --depth 1 "$SRC_URL" "$WORK/src"
fi
SRC="$WORK/src"
echo "== u-boot source: $(git -C "$SRC" log -1 --format='%h %cs %s' 2>/dev/null || echo unknown)"

echo "== patching defconfig / dts / board / env"
python3 - "$SRC" "$TEXT_BASE" "$RAM_SIZE" "$ATAG_ADDR" <<'PYEOF'
import os
import re
import sys

src, text_base, ram_size, atag_addr = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

# 1) defconfig -------------------------------------------------------------
p = os.path.join(src, "configs/zx297520v3_defconfig")
s = open(p, "r", encoding="utf-8").read()
s = re.sub(r"^CONFIG_TEXT_BASE=.*$", "CONFIG_TEXT_BASE=" + text_base, s, flags=re.M)
s = re.sub(r"^CONFIG_BOOTDELAY=.*$", "CONFIG_BOOTDELAY=0", s, flags=re.M)
s = s.replace("# CONFIG_SETUP_MEMORY_TAGS is not set\n", "")
add = []
for sym in [
    "CONFIG_SUPPORT_PASSING_ATAGS=y",
    "CONFIG_SETUP_MEMORY_TAGS=y",
    "CONFIG_CMDLINE_TAG=y",
    "CONFIG_CONSOLE_MUX=y",
    "CONFIG_CMD_LOADB=y",
]:
    if not re.search(r"^" + re.escape(sym.split("=")[0]) + r"=", s, flags=re.M):
        add.append(sym)
if add:
    s = s.rstrip("\n") + "\n" + "\n".join(add) + "\n"
open(p, "w", encoding="utf-8", newline="").write(s)
print("patched defconfig: TEXT_BASE=%s (+%d options)" % (text_base, len(add)))

# 2) DTS memory size -------------------------------------------------------
p = os.path.join(src, "arch/arm/dts/zx297520v3.dtsi")
s = open(p, "r", encoding="utf-8").read()
s2 = re.sub(r"(memory\s*\{[^}]*?reg\s*=\s*<0x20000000\s+)0x[0-9a-fA-F]+(>\s*;)",
            lambda m: m.group(1) + ram_size + m.group(2), s, count=1, flags=re.S)
if s2 != s:
    open(p, "w", encoding="utf-8", newline="").write(s2)
    print("patched dts memory -> %s" % ram_size)
else:
    print("WARN: dts memory node not patched")

# 3) board: bi_arch_number = 7523 + bi_boot_params (ATAG address) ----------
# Mainline U-Boot never sets gd->bd->bi_boot_params (bd_info is zeroed in
# board_init_f), so bootm's ATAG path wrote its tags to address 0 and passed
# r2 = 0 to the kernel.  The vendor 3.4 kernel then fell back to
# PAGE_OFFSET + atag_offset (0xc0000100 -> no ATAG_CORE) and booted with no
# memory bank and no command line -> silent early death.  The stock loader
# (drivers/misc/load.c) sets bi_boot_params = (entry - 0x8000) + 0x100,
# i.e. 0x20440100 for our uImage entry 0x20448000.
p = os.path.join(src, "board/zx/zx297520v3/zx297520v3.c")
s = open(p, "r", encoding="utf-8").read()
if "bi_arch_number" not in s:
    if "#include <asm/global_data.h>" not in s:
        s = s.replace("#include <dm.h>\n",
                      "#include <dm.h>\n#include <asm/global_data.h>\n#include <asm/u-boot.h>\n", 1)
    marker = "\tstruct clk clk = { .id = ZX297520_CPU_WCLK, .dev = clk_dev };\n"
    if marker in s:
        s = s.replace(marker,
                      "\t/* vendor 3.4 kernel is ATAG based: MACH_TYPE_ZX297520V3 = 7523 */\n"
                      "\tgd->bd->bi_arch_number = 7523;\n"
                      "\t/* stock load.c: bi_boot_params = (entry - 0x8000) + 0x100 */\n"
                      "\tgd->bd->bi_boot_params = " + atag_addr + "UL;\n"
                      "\tprintf(\"ATAGs @ 0x%lx  machid %d  DRAM 0x%lx+0x%lx\\n\",\n"
                      "\t       (ulong)gd->bd->bi_boot_params, (int)gd->bd->bi_arch_number,\n"
                      "\t       (ulong)gd->bd->bi_dram[0].start, (ulong)gd->bd->bi_dram[0].size);\n\n" + marker, 1)
        open(p, "w", encoding="utf-8", newline="").write(s)
        print("patched board: bi_arch_number = 7523, bi_boot_params = %s" % atag_addr)
    else:
        print("WARN: board marker not found, machid env will still be used")
else:
    print("board already patched")

# 3b) board_prep_linux: fix ATAG_MEM to the vendor kernel's PHYS_OFFSET -----
# Vendor kernel: PLAT_PHYS_OFFSET = 0x20440000 (ram_base_config_7520v3.h) and
# usable RAM is 0x20440000 + 0x01BC0000 = 0x22000000; the hole below is
# PHYCODE (0x20000000, 3M) / MODEM (0x20300000, 1.25M) shared DDR.  Stock
# bootm's setup_memory_tags passes start = sys_ddr_kernel_start (= entry -
# 0x8000 = 0x20440000) and size = g_sys_kernel_sdram_size (0x01BC0000).
# Mainline U-Boot writes bi_dram = 0x20000000+0x2000000, i.e. a bank starting
# BELOW PLAT_PHYS_OFFSET: with !CONFIG_ARM_PATCH_PHYS_VIRT the kernel maps
# lowmem from 0x20440000 only, so bootmem/mem_map hits PFNs below PHYS_OFFSET
# and dies silently before console_init.  board_prep_linux() runs right after
# boot_prep_linux() wrote the tags, so patch ATAG_MEM in place and dump the
# final tag list (stock bootm prints "===chiid=...,boot_params=..." instead).
prep_fn = r'''
/*
 * Fix up the ATAG_MEM tag for the vendor 3.4 kernel and dump all ATAGs.
 * See build-uboot.sh (3b) for the memory layout rationale.
 */
void board_prep_linux(struct bootm_headers *images)
{
	struct tag *t = (struct tag *)gd->bd->bi_boot_params;

	printf("ATAG dump @ 0x%lx:\n", (ulong)t);
	while (t->hdr.size) {
		switch (t->hdr.tag) {
		case ATAG_CORE:
			t->u.core.flags = 0x1;
			t->u.core.pagesize = 0x1000;
			printf("  core    flags=0x%x pagesize=0x%x rootdev=0x%x\n",
			       t->u.core.flags, t->u.core.pagesize,
			       t->u.core.rootdev);
			break;
		case ATAG_MEM:
			t->u.mem.start = 0x20440000UL;
			t->u.mem.size = 0x01BC0000UL;
			printf("  mem     start=0x%x size=0x%x\n",
			       t->u.mem.start, t->u.mem.size);
			break;
		case ATAG_CMDLINE:
			printf("  cmdline: %s\n", t->u.cmdline.cmdline);
			break;
		default:
			printf("  tag 0x%08x size=%d\n",
			       t->hdr.tag, t->hdr.size);
			break;
		}
		t = tag_next(t);
	}
}
'''
p = os.path.join(src, "board/zx/zx297520v3/zx297520v3.c")
s = open(p, "r", encoding="utf-8").read()
if "board_prep_linux" not in s:
    if "#include <image.h>" not in s:
        s = s.replace("#include <dm.h>\n",
                      "#include <dm.h>\n#include <image.h>\n#include <asm/setup.h>\n", 1)
    s = s.rstrip("\n") + "\n" + prep_fn
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("patched board: board_prep_linux ATAG_MEM = 0x20440000+0x01BC0000")
else:
    print("board_prep_linux already present")

# 3c) clear TTBCR.EAE before jumping to the kernel --------------------------
# Mainline U-Boot is built with CONFIG_ARMV7_LPAE=y, so mmu_setup() programs
# TTBCR = TTBCR_EAE (bit31, long-descriptor page tables) and MAIR.  Its
# cleanup_before_linux() only clears SCTLR.M/C via dcache_disable(); TTBCR is
# left as is.  The vendor 3.4 kernel is built without CONFIG_ARM_LPAE: its
# head.S writes TTBR0 (short-descriptor table) and enables the MMU without
# ever touching TTBCR, so with EAE still set the MMU interprets the short
# tables as long descriptors and the CPU dies silently at __enable_mmu
# (before any printk/console/USB).  Write TTBCR=0 after the MMU is off.
p = os.path.join(src, "arch/arm/cpu/armv7/cpu.c")
s = open(p, "r", encoding="utf-8").read()
anchor = ("\t/*\n"
          "\t * Some CPU need more cache attention before starting the kernel.\n"
          "\t */\n"
          "\tcpu_cache_initialization();\n")
add = ("\t/*\n"
       "\t * zx297520v3: drop LPAE long-descriptor mode (TTBCR.EAE) left by\n"
       "\t * CONFIG_ARMV7_LPAE.  The vendor 3.4 kernel is non-LPAE and never\n"
       "\t * writes TTBCR; leaving EAE set makes its first MMU enable parse\n"
       "\t * short-descriptor tables as long descriptors -> silent hang.\n"
       "\t */\n"
       "\tasm volatile(\"mcr p15, 0, %0, c2, c0, 2\" : : \"r\" (0) : \"memory\");\n"
       "\tisb();\n\n" + anchor)
if "TTBCR.EAE" not in s and anchor in s:
    s = s.replace(anchor, add, 1)
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("patched cpu.c: clear TTBCR.EAE before jumping to kernel")
else:
    print("WARN: cpu.c anchor missing or already patched")

# 4) default env -----------------------------------------------------------
bootargs = ("root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600 "
            "no_console_suspend mtdparts=spi-nor-dt:32k@0x0(zloader),"
            "224k@0x8000(nvrofs),160k@0x40000(uboot),4224k@0x68000(imagefs),"
            "3168k@0x488000(rootfs),384k@0x7a0000(userdata) "
            "boot_reason=0 system=normal")
env = os.path.join(src, "board/zx/zx297520v3/zx297520v3.env")
open(env, "w", encoding="utf-8", newline="\n").write(
    "bootdelay=0\n"
    "bootcmd=echo U-Boot ready for RAM boot\n"
    "stdin=usbacm\n"
    "stdout=usbacm\n"
    "stderr=usbacm\n"
    "machid=0x1d63\n"
    "bootargs=" + bootargs + "\n"
)
print("patched env: usbacm console, machid=0x1d63, stock bootargs")
PYEOF

cd "$SRC"
echo "== configuring"
make ARCH=arm CROSS_COMPILE="$CROSS" zx297520v3_defconfig > "$OUT/defconfig.log" 2>&1
grep -E '^CONFIG_(TEXT_BASE|USB_FUNCTION_ACM|CONSOLE_MUX|SUPPORT_PASSING_ATAGS|SETUP_MEMORY_TAGS|CMDLINE_TAG|CMD_LOADB|CMD_TFTPBOOT|USB_ETHER|USB_ETH_RNDIS)=' .config | tee "$OUT/config-check.txt"

echo "== building"
make ARCH=arm CROSS_COMPILE="$CROSS" -j"$(nproc)" > "$OUT/build.log" 2>&1 || {
  echo "ERROR: u-boot build failed" >&2
  tail -60 "$OUT/build.log" >&2
  exit 1
}

cp u-boot.bin u-boot.map .config "$OUT/"
{
  echo "source         : $(git log -1 --format='%h %cs %s' 2>/dev/null || echo unknown)"
  echo "TEXT_BASE      : $TEXT_BASE"
  echo "RAM_SIZE       : $RAM_SIZE"
  echo "ATAG_ADDR      : $ATAG_ADDR (bi_boot_params)"
  echo "compiler       : $(${CROSS}gcc --version | head -1)"
  echo "u-boot.bin size: $(stat -c %s u-boot.bin) bytes"
  echo "u-boot.bin sha256: $(sha256sum u-boot.bin | cut -d' ' -f1)"
  echo "_start         : $(grep -E '^[0-9a-f]+ +T +_start$' u-boot.map | head -1)"
  echo "__bss_end      : $(grep -E '__bss_end' u-boot.map | tail -1)"
} > "$OUT/provenance.txt"
cat "$OUT/provenance.txt"
ls -l "$OUT/u-boot.bin"
