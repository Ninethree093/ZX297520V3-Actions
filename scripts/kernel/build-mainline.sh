#!/usr/bin/env bash
# build-mainline.sh - build the zx297520v3 mainline kernel (Dösinger tree) for
# RAM-booting on the UZ901 (32MB RAM, no UART available -> USB gadget console).
#
# What it does:
#   1. clones https://gitlab.com/stefandoesinger/zx297520-kernel (branch/commit KREF)
#   2. builds a custom initramfs from the tree's simple-initrd.cpio whose rcS
#      brings up a configfs gadget (ACM ttyGS0 + RNDIS usb0=192.168.5.1) and a
#      telnetd shell, so we can log in from Windows over USB RNDIS without UART.
#   3. config-dlink-dwr932m + tweaks: BLK_DEV_INITRD + INITRAMFS_SOURCE,
#      CMDLINE_FROM_BOOTLOADER (bootargs from U-Boot), CONFIGFS_FS,
#      USB_F_RNDIS/USB_CONFIGFS_RNDIS/USB_ETH_RNDIS, no DEBUG_INFO.
#   4. builds zImage + dtbs, packs zImage+dtb for every zx297520v3-*.dtb.
#
# Outputs in $OUT: zImage, Image, kernel+dtb-*.bin, dtbs/, initrd.cpio,
#                  .config, System.map, config-check.txt, source.txt, sizes.txt
set -euo pipefail

OUT="${OUT:-$PWD/out-mainline}"
WORK="${WORK:-$PWD/mainline-work}"
KREF="${KREF:-dlink}"
BOARD="${BOARD:-zte-k10}"
SRC_URL="${SRC_URL:-https://gitlab.com/stefandoesinger/zx297520-kernel.git}"
CROSS="${CROSS:-arm-linux-gnueabi-}"

mkdir -p "$OUT" "$WORK"
if [ ! -d "$WORK/src/.git" ]; then
  echo "== cloning $SRC_URL ($KREF)"
  rm -rf "$WORK/src"
  if ! git clone --depth 1 -b "$KREF" "$SRC_URL" "$WORK/src" 2>/dev/null; then
    mkdir -p "$WORK/src"
    git -C "$WORK/src" init -q
    git -C "$WORK/src" remote add origin "$SRC_URL"
    git -C "$WORK/src" fetch --depth 1 origin "$KREF"
    git -C "$WORK/src" checkout -q FETCH_HEAD
  fi
fi
SRC="$WORK/src"
git -C "$SRC" log -1 --format='commit %H %cs %s' | tee "$OUT/source.txt"

# ---- 0) board DTS overlay --------------------------------------------------
# Our own board DTS files live in this repo (scripts/kernel/dts) and are copied
# into the kernel tree on every build; the kernel repo itself stays untouched.
OVERLAY="${OVERLAY:-$(cd "$(dirname "$0")" && pwd)/dts}"
if [ -d "$OVERLAY" ]; then
  echo "== overlaying board DTS from $OVERLAY"
  for f in "$OVERLAY"/*.dts; do
    [ -e "$f" ] || continue
    b=$(basename "$f")
    n="${b%.dts}"
    cp -f "$f" "$SRC/arch/arm/boot/dts/zte/$b"
    grep -q "$n.dtb" "$SRC/arch/arm/boot/dts/zte/Makefile" || \
      echo "dtb-\$(CONFIG_SOC_ZX297520V3) += $n.dtb" >> "$SRC/arch/arm/boot/dts/zte/Makefile"
    echo "   + $b"
  done
fi

# ---- 0b) early boot LED stage markers (UZ901 has no usable UART) ----------
# Three RGB LEDs (GPIO 123/124/125 = gpio7 bits 11/12/13, vendor names
# wifi_led / modem_r_led / modem_g_led; all three on = white) encode the boot
# stage, steady state, so a hang can be located with nothing but the eyes:
#   none      (0x0000) = R  __vet_atags returned (lookup ok)
#   blue      (0x0800) = B  after safe_svcmode_maskall
#   green     (0x2000) = A  after GIC/EL3 section
#   blue+grn  (0x2800) = D0 r2 (atags/dtb) outside 0x20000000..0x21ffffff
#   red+grn   (0x3000) = D1 r2 in RAM but [r2] is not a DTB magic
#   all       (0x3800) = D2 r2 ok + DTB magic (transient)
#   Decompressor stages: blue (0x0800) entry, green (0x2000) after DTB check,
#   yellow (0x3000) after cache_off.  (Stage 2 is green since kernel17 so that
#   white uniquely means the kernel L3 marker.)
#   (The decompressor J probe was removed in kernel15: it compared hard-coded
#   image words whose addresses moved with every rebuild.  After a hang the
#   decompressed image is verified from the U-Boot prompt instead, e.g.
#   "crc32 0x20508000 0xcaf258" -> 0xcedfbea7 for the kernel14 image.)
#   Kernel lookup-failure probe (only reached when lookup returns 0):
#                    R = marker 0xCAFEBABE survived at [__proc_info_begin]
#                    G = [__start_rodata]    == 0x74696e69
#                    B = [__initramfs_start] == 0x00088b1f
#   Ladder after the "off" marker (steady colour = last step reached):
#                    blue   (0x0800) = __fixup_pv_table returned
#                    purple (0x1800) = __create_page_tables returned
#                    green  (0x2000) = v7_invalidate_l1 returned        (V1)
#                    yellow (0x3000) = TLBs invalidated, TTBCR/TTBR1 set (V2)
#                    cyan   (0x2800) = PRRR/NMRR written + dsb          (V3)
#                    red    (0x1000) = ThumbEE check passed, crval/SCTLR next (V4)
#                    white  (0x3800) = __v7_setup returned, entering __enable_mmu (L3)
#   Sub-ladder after L3 (kernel16 hung with steady white = L3 reached; probes
#   here run with the MMU on and therefore use the virtual debug mappings
#   0xffa00000/0xffb00000 via zx_led_stage_v):
#                    red    (0x1000) = __turn_mmu_on, about to write SCTLR (MMU enable next)
#                    green  (0x2000) = MMU on, identity fetch + MIDR read ok, jumping to __mmap_switched
#                    cyan   (0x2800) = __mmap_switched, stack loaded, about to bl __memset
#                    yellow (0x3000) = bss cleared (__memset returned), C zx_led_stage(0) next
#                    off    (0x0000) = C zx_led_stage(0) returned (virtual debug mappings work) (L4)
#                    blue   (0x0800) = start_kernel() reached (L5, C marker).
#   Sub-ladder inside __create_page_tables (only relevant if steady = blue):
#                    green  (0x2000) = swapper page table cleared (clear loop done)
#                    yellow (0x3000) = identity map of __turn_mmu_on written
#                    cyan   (0x2800) = kernel sections mapped, kernel_sec_start/end saved
#                    red    (0x1000) = FDT + debug mappings written, about to return
# head.S maps two 1MB phys blocks for early C code at 0xffa00000 (0x01300000,
# PD block) and 0xffb00000 (0x00100000, AON + gpio7 block) so that C code can
# call zx_led_stage() before any driver or ioremap is available.
echo "== patching LED stage markers"
python3 - "$SRC" <<'PYEOF'
import os, sys
src = sys.argv[1]

MACRO = r"""
/* zx297520v3 debug: encode a boot stage on GPIO 123/124/125 (no UART).
 * Uses only r3 and r12.  GPIO mux = 0 (aon 0x13c010[13:8], top 0x13c02c[6:4],
 * pd 0x1303028[9:8]); gpio7 dirout 0x13d1c0, set 0x13d1d8, clr 0x13d1dc. */
.macro zx_led_stage, val
	ldr	r3, =0x13c010
	ldr	r12, [r3]
	bic	r12, r12, #0x3f00
	str	r12, [r3]
	ldr	r3, =0x13c02c
	ldr	r12, [r3]
	bic	r12, r12, #0x70
	str	r12, [r3]
	ldr	r3, =0x1303028
	ldr	r12, [r3]
	bic	r12, r12, #0x300
	str	r12, [r3]
	ldr	r3, =0x13d1c0
	ldrh	r12, [r3]
	orr	r12, r12, #0x3800
	strh	r12, [r3]
	ldr	r3, =0x13d1dc
	ldr	r12, =0x3800
	strh	r12, [r3]
	ldr	r12, =(\val)
	ldr	r3, =0x13d1d8
	strh	r12, [r3]
.endm
/* same, but the stage code is in \reg (not r3/r12) */
.macro zx_led_stage_r, reg
	ldr	r3, =0x13c010
	ldr	r12, [r3]
	bic	r12, r12, #0x3f00
	str	r12, [r3]
	ldr	r3, =0x13c02c
	ldr	r12, [r3]
	bic	r12, r12, #0x70
	str	r12, [r3]
	ldr	r3, =0x1303028
	ldr	r12, [r3]
	bic	r12, r12, #0x300
	str	r12, [r3]
	ldr	r3, =0x13d1c0
	ldrh	r12, [r3]
	orr	r12, r12, #0x3800
	strh	r12, [r3]
	ldr	r3, =0x13d1dc
	ldr	r12, =0x3800
	strh	r12, [r3]
	ldr	r3, =0x13d1d8
	strh	\reg, [r3]
.endm

/* same as zx_led_stage, but for use AFTER the MMU is on: the same registers
 * are reached through the debug mappings 0xffb00000 (AON + gpio7) and
 * 0xffa00000 (PD) created by head.S.  Uses only r3 and r12. */
.macro zx_led_stage_v, val
	ldr	r3, =0xffb3c010
	ldr	r12, [r3]
	bic	r12, r12, #0x3f00
	str	r12, [r3]
	ldr	r3, =0xffb3c02c
	ldr	r12, [r3]
	bic	r12, r12, #0x70
	str	r12, [r3]
	ldr	r3, =0xffa03028
	ldr	r12, [r3]
	bic	r12, r12, #0x300
	str	r12, [r3]
	ldr	r3, =0xffb3d1c0
	ldrh	r12, [r3]
	orr	r12, r12, #0x3800
	strh	r12, [r3]
	ldr	r3, =0xffb3d1dc
	ldr	r12, =0x3800
	strh	r12, [r3]
	ldr	r12, =(\val)
	ldr	r3, =0xffb3d1d8
	strh	r12, [r3]
.endm
"""

HELPER_C = r"""// SPDX-License-Identifier: GPL-2.0-only
/*
 * zx297520v3 boot-stage LED debug (UZ901 has no usable UART).
 *
 * head.S maps two 1MB physical blocks for early C code (before any driver or
 * ioremap is available):
 *   0x01300000 -> 0xffa00000  (PD block:     0x01303028)
 *   0x00100000 -> 0xffb00000  (AON + GPIO7: 0x0013c010, 0x0013c02c, 0x0013d1c0)
 * NOTE: the AON pinmux and gpio7 registers live at 0x0013c0xx/0x0013d0xx, NOT
 * at 0x013c0xx -- the old single-base translation made zx_led_stage() fault on
 * its very first readl() in start_kernel() (LED stayed dark).  Stage codes are
 * written by the kernel patches applied in scripts/kernel/build-mainline.sh.
 */
#include <linux/io.h>
#include <linux/types.h>

#define ZX_DBG_PHYS_PD		0x01300000UL
#define ZX_DBG_VIRT_PD		0xffa00000UL
#define ZX_DBG_PHYS_AON		0x00100000UL
#define ZX_DBG_VIRT_AON		0xffb00000UL

static void __iomem *zx_pd_reg(unsigned long phys)
{
	return (void __iomem *)(ZX_DBG_VIRT_PD + (phys - ZX_DBG_PHYS_PD));
}

static void __iomem *zx_aon_reg(unsigned long phys)
{
	return (void __iomem *)(ZX_DBG_VIRT_AON + (phys - ZX_DBG_PHYS_AON));
}

void zx_led_stage(unsigned int bits)
{
	void __iomem *aon = zx_aon_reg(0x0013c000);
	void __iomem *pd = zx_pd_reg(0x01303000);
	void __iomem *gpio = zx_aon_reg(0x0013d000);
	u32 v;
	u16 w;

	/* mux pins 123/124/125 to GPIO (all mux fields = 0) */
	v = readl(aon + 0x10);
	writel(v & ~0x3f00u, aon + 0x10);
	v = readl(aon + 0x2c);
	writel(v & ~0x70u, aon + 0x2c);
	v = readl(pd + 0x28);
	writel(v & ~0x300u, pd + 0x28);

	/* gpio7 bits 11..13 as outputs, then set the stage code */
	w = readw(gpio + 0x1c0);
	writew(w | 0x3800u, gpio + 0x1c0);
	writew(0x3800u, gpio + 0x1dc);
	writew((u16)bits, gpio + 0x1d8);
}
"""

def sub_once(path, old, new, tag):
    s = open(path, encoding="utf-8").read()
    if new in s:
        print("   already:", tag)
        return
    if old not in s:
        raise SystemExit("ERROR: anchor missing for %s" % tag)
    s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8", newline="").write(s)
    print("   patched:", tag)

# --- decompressor: stages 1 (entry), 2 (DTB ok), 3 (decompressed) ---
p = os.path.join(src, "arch/arm/boot/compressed/head.S")
sub_once(p, '\t\t.section ".start", "ax"\n', MACRO + '\t\t.section ".start", "ax"\n', "compressed macro")
sub_once(p, '\t\tmov\tr8, r2\t\t\t@ save atags pointer\n',
         '\t\tmov\tr8, r2\t\t\t@ save atags pointer\n\t\tzx_led_stage 0x0800\n', "compressed stage 1")
sub_once(p, 'dtb_check_done:\n', 'dtb_check_done:\n\t\tzx_led_stage 0x2000\n', "compressed stage 2")
sub_once(p, '\t\tbl\tcache_off\n', '\t\tbl\tcache_off\n\t\tzx_led_stage 0x3000\n', "compressed stage 3")
sub_once(p, '\t\tbl\tcache_clean_flush\n\t\tbl\tcache_off\n',
         '\t\tbl\tcache_clean_flush\n'
         '\t\t/* zx: full D-cache clean+invalidate by set/way as a safety net */\n'
         '\t\tmov\tr0, #0\n'
         '\t\tmcr\tp15, 0, r0, c7, c10, 4\t@ DSB\n'
         '\t\tmcr\tp15, 0, r0, c7, c14, 0\t@ DCCISW: clean+invalidate all D\n'
         '\t\tmcr\tp15, 0, r0, c7, c10, 4\t@ DSB\n'
         '\t\tbl\tcache_off\n', "decompressor full dcache clean")
# NOTE: the decompressor J probe (hard-coded image word checks right after
# decompress_kernel()) was removed in kernel15: its literal addresses depend on
# the kernel layout (__proc_info_begin etc. move whenever .text grows) and a
# stale literal makes the probe hang with a misleading colour.  Decompression
# is verified from U-Boot with "crc32 0x20508000 0xcaf258" after a hang.
# No usable UART on UZ901: CONFIG_DEBUG_UNCOMPRESS made decompress_kernel()
# print "Uncompressing Linux..." through the PL011 debug console before gunzip,
# polling UART0 FR at 0x01408014.  DEBUG_UNCOMPRESS is disabled in .config
# below; also make error() show red (0x1000) instead of spinning silently so a
# decompression failure is distinguishable from a hang.
p = os.path.join(src, "arch/arm/boot/compressed/misc.c")
sub_once(p, 'void error(char *x)\n{\n\tarch_error(x);\n',
         'extern void zx_dbg_led(unsigned int bits);\n\n'
         'void error(char *x)\n{\n\tzx_dbg_led(0x1000);\n\tarch_error(x);\n',
         "decompressor error LED")
p = os.path.join(src, "arch/arm/boot/compressed/head.S")
sub_once(p, 'reloc_code_end:\n',
         '\t\t.global\tzx_dbg_led\n'
         'zx_dbg_led:\n'
         '\t\tzx_led_stage_r r0\n'
         '\t\tbx\tlr\n'
         '\n'
         'reloc_code_end:\n', "decompressor C LED helper")

# --- kernel head.S: stages A..R + GPIO page mapping ---
p = os.path.join(src, "arch/arm/kernel/head.S")
sub_once(p, '\t__HEAD\nENTRY(stext)\n', MACRO + '\t__HEAD\nENTRY(stext)\n', "kernel head macro")
sub_once(p, 'skip_zx_hack:\n', 'skip_zx_hack:\n\tzx_led_stage 0x2000\n', "stage A skip_zx_hack")
sub_once(p, '\tsafe_svcmode_maskall r9\n', '\tsafe_svcmode_maskall r9\n\tzx_led_stage 0x0800\n', "stage B svc mode")
# I1..I3: lookup returned 0 and the table words are garbage.  U-Boot writes
# 0xCAFEBABE to 0x20f831d0 before bootz.  R = marker survived at the table,
# G = [__start_rodata] == 0x74696e69 (offset 0x84b000), B = [__initramfs_start]
# == 0x00088b1f (offset 0xa8d0c0).  Tells whether decompression ever wrote the
# table area and whether the image is intact before/after it.
sub_once(p, '\tbl\t__lookup_processor_type\t\t@ r5=procinfo r9=cpuid\n',
         '\tbl\t__lookup_processor_type\t\t@ r5=procinfo r9=cpuid\n'
         '\tcmp\tr5, #0\n'
         '\tbne\t.Lzx_lookup_ok\n'
         '\tadr_l\tr6, __proc_info_begin\n'
         '\tmov\tr5, #0\n'
         '\tldr\tr3, [r6]\n'
         '\tldr\tr12, =0xcafebabe\n'
         '\tcmp\tr3, r12\n'
         '\torreq\tr5, r5, #0x1000\n'
         '\tadr_l\tr6, __start_rodata\n'
         '\tldr\tr3, [r6]\n'
         '\tldr\tr12, =0x74696e69\n'
         '\tcmp\tr3, r12\n'
         '\torreq\tr5, r5, #0x2000\n'
         '\tadr_l\tr6, __initramfs_start\n'
         '\tldr\tr3, [r6]\n'
         '\tldr\tr12, =0x00088b1f\n'
         '\tcmp\tr3, r12\n'
         '\torreq\tr5, r5, #0x0800\n'
         '\tzx_led_stage_r r5\n'
         '\tb\t.\n'
         '.Lzx_lookup_ok:\n', "stage I1..I3 marker + rodata/initramfs words")
# D0/D1/D2: sanity of r2 (atags/dtb pointer) before __vet_atags touches it,
# then R once __vet_atags returned.
sub_once(p, '\tbl\t__vet_atags\n',
         '\tmov\tr3, r2, lsr #25\n'
         '\tcmp\tr3, #0x10\n'
         '\tbne\t.Lzx_r2_bad\n'
         '\ttst\tr2, #3\n'
         '\tbne\t.Lzx_r2_bad\n'
         '\tldr\tr3, [r2]\n'
         '\tldr\tr12, =0xedfe0dd0\n'
         '\tcmp\tr3, r12\n'
         '\tbne\t.Lzx_r2_notdtb\n'
         '\tzx_led_stage 0x3800\n'
         '\tb\t.Lzx_r2_done\n'
         '.Lzx_r2_notdtb:\n'
         '\tzx_led_stage 0x3000\n'
         '\tb\t.\n'
         '.Lzx_r2_bad:\n'
         '\tzx_led_stage 0x2800\n'
         '\tb\t.\n'
         '.Lzx_r2_done:\n'
         '\tbl\t__vet_atags\n'
         '\tzx_led_stage 0x0000\n', "stage D0/D1/D2 r2 + R vet_atags")
# Ladder after the "off" marker (all pre-MMU, physical addresses):
#   blue   (0x0800) = __fixup_pv_table returned
#   purple (0x1800) = __create_page_tables returned (page tables built)
#   yellow (0x3000) = __v7_setup (proc init) returned, about to __enable_mmu
sub_once(p, '\tbl\t__fixup_pv_table\n',
         '\tbl\t__fixup_pv_table\n\tzx_led_stage 0x0800\n', "stage L1 fixup_pv done")
sub_once(p, '\tbl\t__create_page_tables\n',
         '\tbl\t__create_page_tables\n\tzx_led_stage 0x1800\n', "stage L2 page tables done")
sub_once(p, '1:\tb\t__enable_mmu\n',
         '1:\tzx_led_stage 0x3800\n\tb\t__enable_mmu\n', "stage L3 proc init done")
# Sub-ladder after L3 (kernel16: steady white = L3 reached, hang before L4).
# __turn_mmu_on runs with the MMU off up to the SCTLR write and with the MMU
# on (identity map) afterwards, so the first probe uses physical addresses and
# the second one the virtual debug mappings.
sub_once(p, '\tinstr_sync\n\tmcr\tp15, 0, r0, c1, c0, 0\t\t@ write control reg\n',
         '\tinstr_sync\n\tzx_led_stage 0x1000\n\tmcr\tp15, 0, r0, c1, c0, 0\t\t@ write control reg\n',
         "stage M0 before SCTLR write (MMU about to be enabled)")
sub_once(p, '\tmov\tr3, r3\n\tmov\tr3, r13\n\tret\tr3\n',
         '\tmov\tr3, r3\n\tzx_led_stage_v 0x2000\n\tmov\tr3, r13\n\tret\tr3\n',
         "stage M1 MMU on, identity fetch ok")
# Sub-ladder inside __create_page_tables.  Each probe sits at a point where
# r3/r12 are dead, and zx_led_stage only touches r3 and r12.
CLEAR_LOOP = ('1:\tstr\tr3, [r0], #4\n'
              '\tstr\tr3, [r0], #4\n'
              '\tstr\tr3, [r0], #4\n'
              '\tstr\tr3, [r0], #4\n'
              '\tteq\tr0, r6\n'
              '\tbne\t1b\n')
sub_once(p, CLEAR_LOOP, CLEAR_LOOP + '\tzx_led_stage 0x2000\n', "stage P1 pgd cleared")
ID_LOOP = ('1:\torr\tr3, r7, r5, lsl #SECTION_SHIFT\t@ flags + kernel base\n'
           '\tstr\tr3, [r4, r5, lsl #PMD_ENTRY_ORDER]\t@ identity mapping\n'
           '\tcmp\tr5, r6\n'
           '\taddlo\tr5, r5, #1\t\t\t@ next section\n'
           '\tblo\t1b\n')
sub_once(p, ID_LOOP, ID_LOOP + '\tzx_led_stage 0x3000\n', "stage P2 identity map done")
sub_once(p, '\tstr\tr3, [r5]\t\t\t@ Save physical end of kernel (LE)\n',
         '\tstr\tr3, [r5]\t\t\t@ Save physical end of kernel (LE)\n'
         '\tzx_led_stage 0x2800\n', "stage P3 kernel map done")
sub_once(p, '\tret\tlr\nENDPROC(__create_page_tables)',
         '\tzx_led_stage 0x1000\n\tret\tlr\nENDPROC(__create_page_tables)',
         "stage P4 page tables end")
FDT_ANCHOR = ('\tstrne\tr6, [r3], #1 << PMD_ENTRY_ORDER\n'
              '\taddne\tr6, r6, #1 << SECTION_SHIFT\n'
              '\tstrne\tr6, [r3]\n')
MAP = FDT_ANCHOR + (
    '\n\t/* zx debug: map phys 0x01300000 (PD 0x1303028) at 0xffa00000 */\n'
    '\tldr\tr6, [r10, #PROCINFO_IO_MMUFLAGS]\n'
    '\tldr\tr3, =0x01300000\n'
    '\torr\tr3, r6, r3\n'
    '\tldr\tr0, =0xffa00000\n'
    '\tadd\tr0, r4, r0, lsr #(SECTION_SHIFT - PMD_ENTRY_ORDER)\n'
    '\tstr\tr3, [r0]\n'
    '\n\t/* zx debug: map phys 0x00100000 (AON 0x13c010/0x13c02c, gpio7 0x13d1c0)\n'
    '\t * at 0xffb00000 -- these registers are NOT in the 0x01300000 block. */\n'
    '\tldr\tr3, =0x00100000\n'
    '\torr\tr3, r6, r3\n'
    '\tldr\tr0, =0xffb00000\n'
    '\tadd\tr0, r4, r0, lsr #(SECTION_SHIFT - PMD_ENTRY_ORDER)\n'
    '\tstr\tr3, [r0]\n')
sub_once(p, FDT_ANCHOR, MAP, "kernel head gpio mapping")

# --- proc-v7.S: probes inside __v7_setup (pre-MMU, physical addresses) ---
# A steady purple (L2) in kernel15 meant __create_page_tables returned and the
# jump to __v7_setup was taken, but head.S 1: (L3) was never reached.  These
# probes locate the failing step inside __v7_setup:
#   green  (0x2000) = __v7_setup entry reached (jump target ok)          V1
#   yellow (0x3000) = do_invalidate_l1 / v7_invalidate_l1 returned       V2
#   cyan   (0x2800) = TLB invalidate + TTBCR/TTBR1 written              V3
#   red    (0x1000) = PRRR/NMRR written + dsb (ThumbEE/crval/SCTLR next) V4
#   white  (0x3800) = returned to head.S 1: (L3 probe) -> __enable_mmu
# The macro only uses r3/r12, which are dead at every insertion point.
p = os.path.join(src, "arch/arm/mm/proc-v7.S")
sub_once(p, '\n__v7_setup:\n\tdo_invalidate_l1\n\n__v7_setup_cont:\n',
         MACRO + '\n__v7_setup:\n\tzx_led_stage 0x2000\n\tdo_invalidate_l1\n\n__v7_setup_cont:\n',
         "proc-v7 macro + stage V1 entry")
sub_once(p, '\tdo_invalidate_l1\n\n__v7_setup_cont:\n',
         '\tdo_invalidate_l1\n\tzx_led_stage 0x3000\n\n__v7_setup_cont:\n',
         "stage V2 invalidate_l1 done")
sub_once(p, '\tv7_ttb_setup r10, r4, r5, r8, r3\t@ TTBCR, TTBRx setup\n',
         '\tv7_ttb_setup r10, r4, r5, r8, r3\t@ TTBCR, TTBRx setup\n\tzx_led_stage 0x2800\n',
         "stage V3 ttb setup done")
sub_once(p, '\tdsb\t\t\t\t\t@ Complete invalidations\n',
         '\tdsb\t\t\t\t\t@ Complete invalidations\n\tzx_led_stage 0x1000\n',
         "stage V4 prrr/nmrr done")
sub_once(p, '\tret\tlr\t\t\t\t@ return to head.S:__ret\nENDPROC(__v7_setup)\n',
         '\tret\tlr\t\t\t\t@ return to head.S:__ret\n\t.ltorg\nENDPROC(__v7_setup)\n',
         "proc-v7 literal pool")

# __mmap_switched (MMU on): cyan before bss clear, yellow after it, off = the
# C zx_led_stage(0) call returned with working virtual debug mappings.
p = os.path.join(src, "arch/arm/kernel/head-common.S")
sub_once(p, '\tsub\tr2, r1, r0\n\tmov\tr1, #0\n\tbl\t__memset\t\t\t@ clear .bss\n',
         '\tsub\tr2, r1, r0\n\tmov\tr1, #0\n\tzx_led_stage_v 0x2800\n\tbl\t__memset\t\t\t@ clear .bss\n',
         "stage M2 before bss clear")
sub_once(p, '\tbl\t__memset\t\t\t@ clear .bss\n',
         '\tbl\t__memset\t\t\t@ clear .bss\n'
         '\tzx_led_stage_v 0x3000\n'
         '\tmov\tr0, #0x0000\n'
         '\tbl\tzx_led_stage\n', "mmap_switched L4 off probe")

# --- C helper + Makefile ---
helper = os.path.join(src, "arch/arm/mach-zte/zx-dbg-led.c")
open(helper, "w", encoding="utf-8", newline="\n").write(HELPER_C)
print("   wrote: arch/arm/mach-zte/zx-dbg-led.c")
p = os.path.join(src, "arch/arm/mach-zte/Makefile")
sub_once(p, 'obj-$(CONFIG_SOC_ZX297520V3) += zx297520v3.o\n',
         'obj-$(CONFIG_SOC_ZX297520V3) += zx297520v3.o\nobj-$(CONFIG_SOC_ZX297520V3) += zx-dbg-led.o\n',
         "mach-zte Makefile")
# blue LED from start_kernel(): proves lookup+page tables+mmu switch worked
p = os.path.join(src, "init/main.c")
sub_once(p, '\tchar *command_line;\n\tchar *after_dashes;\n\n\tset_task_stack_end_magic(&init_task);\n',
         '\tchar *command_line;\n\tchar *after_dashes;\n'
         '#ifdef CONFIG_SOC_ZX297520V3\n'
         '\textern void zx_led_stage(unsigned int bits);\n'
         '#endif\n\n'
         '\tset_task_stack_end_magic(&init_task);\n'
         '#ifdef CONFIG_SOC_ZX297520V3\n'
         '\tzx_led_stage(0x0800);\n'
         '#endif\n', "start_kernel reached marker")
PYEOF

# ---- 1) custom initramfs --------------------------------------------------
echo "== building initramfs"
rm -rf "$WORK/initrd"
mkdir -p "$WORK/initrd"
# NOTE: the cpio contains char device nodes (dev/null, dev/tty...) which a
# non-root runner cannot mknod -> cpio exits 2 after extracting everything
# else.  Ignore that exit code and check busybox is there; devtmpfs provides
# /dev at boot anyway.
( cd "$WORK/initrd" && cpio -idmu --no-absolute-filenames < "$SRC/simple-initrd.cpio" >/dev/null 2>&1 || true )
ls -l "$WORK/initrd/bin/busybox" >/dev/null
rm -rf "$WORK/initrd/dev"
mkdir -p "$WORK/initrd/dev"
cat > "$WORK/initrd/etc/init.d/rcS" <<'EOF'
#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin

/bin/mount -t proc proc /proc 2>/dev/null
/bin/mount -t sysfs sysfs /sys 2>/dev/null
/bin/mount -t debugfs none /sys/kernel/debug 2>/dev/null
/bin/mount -t devtmpfs devtmpfs /dev 2>/dev/null
mkdir -p /dev/pts /dev/shm /tmp
/bin/mount -t devpts none /dev/pts -o mode=666,ptmxmode=666 2>/dev/null
chmod 1777 /tmp

echo "=== zx29 mainline initramfs ==="
cat /proc/version
cat /proc/cmdline

# --- LED heartbeat (UZ901 has no usable UART) --------------------------------
# All registered gpio-leds are toggled together: on the UZ901 the real LEDs
# are GPIO 123/124/125/127, which are covered by both the k10 and the uz901
# DTS.  3 slow blinks = init reached, 5 fast blinks = USB gadget is bound.
LEDS=$(ls /sys/class/leds/*/brightness 2>/dev/null)
led_all() { for l in $LEDS; do echo "$1" > "$l" 2>/dev/null; done; }
if [ -n "$LEDS" ]; then
  # stage 7: all LEDs steady on for 0.6s = initramfs reached
  led_all 1; sleep 0.6; led_all 0
  for i in 1 2 3; do led_all 1; sleep 0.3; led_all 0; sleep 0.3; done
fi

# configfs gadget: ACM (ttyGS0) + RNDIS (usb0)
/bin/mount -t configfs none /sys/kernel/config 2>/dev/null
G=/sys/kernel/config/usb_gadget/g1
if [ -d /sys/kernel/config/usb_gadget ]; then
  mkdir -p $G
  echo 0x1d6b > $G/idVendor
  echo 0x0104 > $G/idProduct
  echo 0x0100 > $G/bcdDevice
  echo 0x0200 > $G/bcdUSB
  mkdir -p $G/strings/0x409
  echo "0123456789" > $G/strings/0x409/serialnumber
  echo "zx29" > $G/strings/0x409/manufacturer
  echo "zx29 mainline gadget" > $G/strings/0x409/product
  mkdir -p $G/configs/c.1/strings/0x409
  echo "acm+rndis" > $G/configs/c.1/strings/0x409/configuration
  echo 250 > $G/configs/c.1/MaxPower
  mkdir -p $G/functions/acm.usb0
  mkdir -p $G/functions/rndis.usb0
  ln -sf $G/functions/acm.usb0 $G/configs/c.1/acm.usb0
  ln -sf $G/functions/rndis.usb0 $G/configs/c.1/rndis.usb0
  UDC=$(ls /sys/class/udc 2>/dev/null | head -1)
  if [ -n "$UDC" ]; then
    echo "$UDC" > $G/UDC
    echo "gadget bound to UDC $UDC"
  else
    echo "WARN: no UDC found"
  fi
else
  echo "WARN: configfs not mounted"
fi

ifconfig lo 127.0.0.1 2>/dev/null
sleep 2
ifconfig usb0 192.168.5.1 netmask 255.255.255.0 up 2>/dev/null
telnetd -l /bin/sh 2>/dev/null && echo "telnetd started on 192.168.5.1"

if [ -c /dev/ttyGS0 ]; then
  ( setsid sh -c 'exec sh -i </dev/ttyGS0 >/dev/ttyGS0 2>&1' & )
  echo "shell on /dev/ttyGS0 started"
fi
echo "gadget ready: usb0=192.168.5.1 (telnet) + ttyGS0 (shell)"
if [ -n "$LEDS" ]; then
  for i in 1 2 3 4 5; do led_all 1; sleep 0.12; led_all 0; sleep 0.12; done
  # leave all LEDs on: initramfs finished (gadget bound or attempted)
  led_all 1
fi

while true; do sleep 3600; done
EOF
chmod +x "$WORK/initrd/etc/init.d/rcS"
rm -f "$OUT/initrd.cpio"
( cd "$WORK/initrd" && find . -print0 | cpio --null -o -H newc > "$OUT/initrd.cpio" 2>/dev/null )
ls -l "$OUT/initrd.cpio"

# ---- 2) kernel config -----------------------------------------------------
echo "== configuring"
cp "$SRC/config-dlink-dwr932m" "$SRC/.config"
CFG="$SRC/scripts/config"
"$CFG" --file "$SRC/.config" \
  --enable  BLK_DEV_INITRD \
  --set-str INITRAMFS_SOURCE "$OUT/initrd.cpio" \
  --disable CMDLINE_FORCE \
  --disable CMDLINE_EXTEND \
  --enable  CMDLINE_FROM_BOOTLOADER \
  --set-str CMDLINE "console=ttyAMA0,921600 root=/dev/ram0 rw" \
  --enable  CONFIGFS_FS \
  --enable  USB_F_RNDIS \
  --enable  USB_CONFIGFS_RNDIS \
  --enable  USB_ETH_RNDIS \
  --disable DEBUG_INFO \
  --disable DEBUG_UNCOMPRESS

make -C "$SRC" ARCH=arm CROSS_COMPILE="$CROSS" olddefconfig >/dev/null
grep -E '^(CONFIG_BLK_DEV_INITRD|CONFIG_INITRAMFS_SOURCE|CONFIG_CMDLINE=|CONFIG_CMDLINE_FROM_BOOTLOADER|CONFIG_CMDLINE_FORCE|CONFIG_CONFIGFS_FS|CONFIG_USB_F_RNDIS|CONFIG_USB_CONFIGFS_RNDIS|CONFIG_USB_ETH_RNDIS|CONFIG_ARM_APPENDED_DTB|CONFIG_DEBUG_INFO|CONFIG_DEBUG_UNCOMPRESS|CONFIG_MODULES|CONFIG_USB_CONFIGFS_ACM|CONFIG_USB_DWC2|CONFIG_USB_ETH)=' \
  "$SRC/.config" | tee "$OUT/config-check.txt"

# ---- 3) build -------------------------------------------------------------
echo "== building"
make -C "$SRC" -j"$(nproc)" ARCH=arm CROSS_COMPILE="$CROSS" zImage dtbs 2>&1 | tail -25

echo "== collecting outputs"
cp "$SRC/arch/arm/boot/zImage" "$OUT/zImage"
cp "$SRC/arch/arm/boot/Image" "$OUT/Image"
cp "$SRC/.config" "$OUT/.config"
cp "$SRC/System.map" "$OUT/System.map"
rm -rf "$OUT/dtbs"; mkdir -p "$OUT/dtbs"
cp "$SRC"/arch/arm/boot/dts/zte/zx297520v3-*.dtb "$OUT/dtbs/" 2>/dev/null || true
rm -f "$OUT"/kernel+dtb-*.bin
for d in "$OUT"/dtbs/*.dtb; do
  b=$(basename "$d" .dtb)
  cat "$OUT/zImage" "$d" > "$OUT/kernel+dtb-${b}.bin"
done
{
  echo "source: $(cat "$OUT/source.txt")"
  echo "gcc: $(${CROSS}gcc --version | head -1)"
  ls -l "$OUT/Image" "$OUT/zImage" "$OUT/initrd.cpio"
  echo "--- kernel+dtb sizes ---"
  ls -l "$OUT"/kernel+dtb-*.bin
  echo "--- decompressed Image at zreladdr 0x20508000 (TEXT_OFFSET 0x508000) ---"
  sz=$(stat -c%s "$OUT/Image")
  echo "Image=$sz start=0x20508000 end=$(printf '0x%x' $((0x20508000 + sz))) (RAM ends 0x22000000, U-Boot 0x21DF0000)"
  echo "zspram no-map = 0x20000000-0x20440000, appended DTB is at 0x20008000+zImage"
} | tee "$OUT/sizes.txt"

if [ -n "${BOARD:-}" ] && [ -f "$OUT/kernel+dtb-zx297520v3-${BOARD}.bin" ]; then
  cp "$OUT/kernel+dtb-zx297520v3-${BOARD}.bin" "$OUT/kernel+dtb-default.bin"
  echo "default board: $BOARD"
fi
