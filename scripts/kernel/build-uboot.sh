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
# Early handoff experiment variants (see docs/ramboot-debug.md 4.1):
#   full          - current build, keep all board_early_init_f writes
#   no-actlr      - skip ACTLR bit writes (c1,c1,2 bit10|11; c1,c1,0 bit10)
#   no-arch-timer - skip CNTFRQ + CNTP_CTL writes (keeps timer mux/div)
#   minimal       - skip ACTLR + CNTFRQ/CNTP_CTL + timer mux/div writes
HANDOFF="${UBOOT_HANDOFF:-full}"
case "$HANDOFF" in
  full|no-actlr|no-arch-timer|minimal) ;;
  *) echo "ERROR: invalid UBOOT_HANDOFF='$HANDOFF' (full|no-actlr|no-arch-timer|minimal)" >&2; exit 2 ;;
esac

mkdir -p "$OUT" "$WORK"
if [ ! -d "$WORK/src/.git" ]; then
  echo "== cloning $SRC_URL"
  rm -rf "$WORK/src"
  git clone --depth 1 "$SRC_URL" "$WORK/src"
fi
SRC="$WORK/src"
echo "== u-boot source: $(git -C "$SRC" log -1 --format='%h %cs %s' 2>/dev/null || echo unknown)"

echo "== patching defconfig / dts / board / env (handoff=$HANDOFF)"
python3 - "$SRC" "$TEXT_BASE" "$RAM_SIZE" "$ATAG_ADDR" "$HANDOFF" <<'PYEOF'
import os
import re
import sys

src, text_base, ram_size, atag_addr, handoff = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]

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

# 3d) handoff parity with the stock loader + pre-jump diagnostics ----------
# Stock U-Boot (announce_and_cleanup) only calls udc_disconnect() and
# cleanup_before_linux(): it never tears devices down.  Mainline bootm calls
# dm_remove_devices_active() which invokes remove() on every active device
# (usb@1500000 -> usb_del_gadget_udc + phy shutdown, serial, timer, clocks),
# changing the hardware state the vendor kernel is handed.  Drop that call so
# the handoff matches the stock loader, and dump the final CPU state, the
# ATAG words, the kernel entry word and the shared hw-spinlock registers
# (ZX_MATRIX_CRM + 0x170..0x17c) right before the jump; clear any stale lock
# bit so the kernel's early hw_spin_lock() in zx29_clock_init()/pcu_init()
# cannot spin forever.
p = os.path.join(src, "arch/arm/lib/bootm.c")
s = open(p, "r", encoding="utf-8").read()
if "zx297520v3: keep devices alive" not in s:
    old = "\tdm_remove_devices_active();\n"
    if old in s:
        s = s.replace(old,
                      "\t/* zx297520v3: keep devices alive - match the stock loader handoff */\n",
                      1)
        print("patched bootm.c: dm_remove_devices_active() dropped")
    else:
        print("WARN: dm_remove_devices_active() call not found")
anchor = "\t\tkernel_entry(0, machid, r2);\n"
diag = r'''		{
		unsigned int v_sctlr, v_ttbcr, v_ttbr0, v_ttbr1, v_dacr, v_vbar;
		unsigned int v_cpacr, v_midr, v_l0, v_l1, v_l2, v_l3, v_atag0, v_k0, v_gicd;
		unsigned int v_r170, v_r174, v_r178, v_r17c, v_cksel, v_ckdiv;
		unsigned int v_low0, v_low1, v_lowsum, v_lownz;
		volatile unsigned int *v_p;

		asm volatile("mrc p15, 0, %0, c1, c0, 0" : "=r" (v_sctlr));
		asm volatile("mrc p15, 0, %0, c2, c0, 2" : "=r" (v_ttbcr));
		asm volatile("mrc p15, 0, %0, c2, c0, 0" : "=r" (v_ttbr0));
		asm volatile("mrc p15, 0, %0, c2, c0, 1" : "=r" (v_ttbr1));
		asm volatile("mrc p15, 0, %0, c3, c0, 0" : "=r" (v_dacr));
		asm volatile("mrc p15, 0, %0, c12, c0, 0" : "=r" (v_vbar));
		asm volatile("mrc p15, 0, %0, c1, c0, 2" : "=r" (v_cpacr));
		asm volatile("mrc p15, 0, %0, c0, c0, 0" : "=r" (v_midr));
		v_l0 = *(volatile unsigned int *)0x01306170UL;
		v_l1 = *(volatile unsigned int *)0x01306174UL;
		v_l2 = *(volatile unsigned int *)0x01306178UL;
		v_l3 = *(volatile unsigned int *)0x0130617CUL;
		v_atag0 = *(volatile unsigned int *)(unsigned long)r2;
		v_k0 = *(volatile unsigned int *)(unsigned long)kernel_entry;
		v_gicd = *(volatile unsigned int *)0x0F2000000UL;
		printf("zx pre-jump: GICD_CTLR=%08x\n", v_gicd);
		printf("zx pre-jump: SCTLR=%08x TTBCR=%08x TTBR0=%08x TTBR1=%08x\n",
		       v_sctlr, v_ttbcr, v_ttbr0, v_ttbr1);
		printf("zx pre-jump: DACR=%08x VBAR=%08x CPACR=%08x MIDR=%08x\n",
		       v_dacr, v_vbar, v_cpacr, v_midr);
		printf("zx pre-jump: r2=%08x [r2]=%08x [ep]=%08x\n",
		       (unsigned int)r2, v_atag0, v_k0);
		printf("zx pre-jump: hwlock %08x %08x %08x %08x\n",
		       v_l0, v_l1, v_l2, v_l3);
		v_r170 = *(volatile unsigned int *)0x013B170UL;
		v_r174 = *(volatile unsigned int *)0x013B174UL;
		v_r178 = *(volatile unsigned int *)0x013B178UL;
		v_r17c = *(volatile unsigned int *)0x013B17CUL;
		v_cksel = *(volatile unsigned int *)0x013B03CUL;
		v_ckdiv = *(volatile unsigned int *)0x013B048UL;
		printf("zx extra: CRM+170=%08x +174=%08x +178=%08x +17c=%08x\n",
		       v_r170, v_r174, v_r178, v_r17c);
		printf("zx extra: RM_MOD_CLKSEL=%08x RM_MOD_CLKDIV=%08x\n",
		       v_cksel, v_ckdiv);
		v_lowsum = 0;
		v_lownz = 0;
		for (v_p = (volatile unsigned int *)0x20000000UL;
		     v_p < (volatile unsigned int *)0x20440000UL; v_p++) {
			unsigned int v_w = *v_p;
			v_lowsum += v_w;
			if (v_w)
				v_lownz++;
		}
		v_low0 = *(volatile unsigned int *)0x20000000UL;
		v_low1 = *(volatile unsigned int *)0x20400000UL;
		printf("zx extra: lowddr sum=%08x nz=%u w@20000000=%08x w@20400000=%08x\n",
		       v_lowsum, v_lownz, v_low0, v_low1);
		if (v_l0 & 1)
			*(volatile unsigned int *)0x01306170UL = v_l0 & ~1u;
		if (v_l1 & 1)
			*(volatile unsigned int *)0x01306174UL = v_l1 & ~1u;
		if (v_l2 & 1)
			*(volatile unsigned int *)0x01306178UL = v_l2 & ~1u;
		if (v_l3 & 1)
			*(volatile unsigned int *)0x0130617CUL = v_l3 & ~1u;
		/* zx297520v3: the vendor 3.4 kernel uses high vectors (SCTLR.V=1)
		 * and never writes VBAR.  Mainline U-Boot (CONFIG_HAS_VBAR) leaves
		 * VBAR pointing at its own relocated vector table, so the first IRQ
		 * taken by the kernel would jump into stale U-Boot code.  Restore the
		 * high-vector base that the stock loader/BootROM leaves in VBAR. */
		asm volatile("mov r0, #0xff000000\n\t"
			     "orr r0, r0, #0x00ff0000\n\t"
			     "mcr p15, 0, r0, c12, c0, 0\n\t"
			     "isb\n\t"
			     : : : "r0", "memory");
		asm volatile("mrc p15, 0, %0, c12, c0, 0" : "=r" (v_vbar));
		printf("zx pre-jump: VBAR restored to %08x\n", v_vbar);
	}
'''
if "zx pre-jump" not in s and anchor in s:
    s = s.replace(anchor, diag + anchor, 1)
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("patched bootm.c: pre-jump CPU/hwlock diagnostics added")
else:
    print("WARN: bootm.c jump anchor missing or already patched")
open(p, "w", encoding="utf-8", newline="").write(s)

# 3e) keep the BootROM GIC/SCR state the vendor 3.4 kernel expects ----------
# zx_gic_secure_setup() (stefand/gic, meant for mainline GICv3 kernels) writes
# GICD_CTLR = ARE_NS|DS, SCR_EL3.NS=1, ICC_SRE and PPI modes.  The vendor 3.4
# kernel however drives a GICv2-style driver: it writes GICD_CTLR=1 and reads
# IAR/EOI from the memory-mapped GICC at 0x02900000, and never touches ICC_SRE
# or the ICC_* system registers.  With DS=1 ARE_NS is RAO/WI, so the vendor
# driver can never get back to legacy routing: no timer IRQ reaches the CPU and
# the kernel hangs in calibrate_delay() right after local_irq_enable().  The
# stock loader never touches the GIC at all, so skip the setup.
p = os.path.join(src, "board/zx/zx297520v3/zx297520v3.c")
s = open(p, "r", encoding="utf-8").read()
old = "\tzx_gic_secure_setup();\n"
new = ("\t/* zx297520v3: keep BootROM GIC/SCR state for the vendor 3.4 kernel"
       " (see build-uboot.sh 3e) */\n"
       "\t/* zx_gic_secure_setup(); */\n")
if "keep BootROM GIC/SCR state" not in s and old in s:
    s = s.replace(old, new, 1)
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("patched board: zx_gic_secure_setup() skipped for vendor kernel")
else:
    print("WARN: zx_gic_secure_setup call not found or already patched")

# 3f) early handoff experiment variants --------------------------------
# The vendor 3.4 kernel is normally entered from the stock 2011 U-Boot, which
# does not touch ACTLR / CNTFRQ / CNTP_CTL / the timer mux.  Mainline U-Boot's
# board_early_init_f() does.  These switches allow building control images that
# progressively drop those writes to see which one disturbs the vendor kernel
# (see docs/ramboot-debug.md 4.1):
#   no-actlr      -> skip only the ACTLR bit writes
#   no-arch-timer -> skip CNTFRQ and CNTP_CTL (the timer mux/div writes stay)
#   minimal       -> skip ACTLR, CNTFRQ/CNTP_CTL and the timer mux/div writes
p = os.path.join(src, "board/zx/zx297520v3/zx297520v3.c")
s = open(p, "r", encoding="utf-8").read()

# Always identify the variant on the USB console.
banner_anchor = '\tprintf("CPU running at %lu MHz\\n", clk_get_rate(&clk) / 1000000);\n'
banner_line = ('\tprintf("CPU running at %lu MHz\\n", clk_get_rate(&clk) / 1000000);\n'
               '\t/* handoff-mode-banner */\n'
               '\tprintf("handoff mode: ' + handoff + '\\n");\n')
if "handoff-mode-banner" not in s and banner_anchor in s:
    s = s.replace(banner_anchor, banner_line, 1)
    print("patched board: handoff mode banner = %s" % handoff)
else:
    print("WARN: handoff banner anchor missing or already patched")

if handoff in ("no-actlr", "minimal"):
    old_actlr = (
        '\t// allow non-secure access\n'
        '\tasm volatile("mrc p15, 0, %0, c1, c1, 2" : "=r" (val));\n'
        '\tval |= BIT(10) | BIT(11);\n'
        '\tasm volatile("mcr p15, 0, %0, c1, c1, 2" : : "r" (val));\n'
        '\n'
        '\tasm volatile("mrc p15, 0, %0, c1, c1, 0" : "=r" (val));\n'
        '\tval |= BIT(10);\n'
        '\tasm volatile("mcr p15, 0, %0, c1, c1, 0" : : "r" (val));\n'
    )
    if old_actlr in s:
        s = s.replace(old_actlr,
                      '\t/* handoff mode: ACTLR bit writes skipped (stock loader does not set them) */\n',
                      1)
        print("patched board: ACTLR writes skipped")
    else:
        print("WARN: ACTLR block not found (already patched?)")

if handoff in ("no-arch-timer", "minimal"):
    old_cntfrq = (
        '\t// setup arch timer:\n'
        '\t// setup frequency\n'
        '\tval = CFG_SYS_HZ_CLOCK;\n'
        '\tasm volatile("mcr p15, 0, %0, c14, c0, 0" : : "r" (val));\n'
    )
    old_cntp = (
        '\t// just in case phys timer is not started\n'
        '\tval = 1;\n'
        '\tasm volatile("mcr p15, 0, %0, c14, c2, 1" : : "r" (val));\n'
    )
    if old_cntfrq in s:
        s = s.replace(old_cntfrq, '\t/* handoff mode: CNTFRQ write skipped */\n', 1)
        print("patched board: CNTFRQ write skipped")
    else:
        print("WARN: CNTFRQ block not found (already patched?)")
    if old_cntp in s:
        s = s.replace(old_cntp, '\t/* handoff mode: CNTP_CTL write skipped */\n', 1)
        print("patched board: CNTP_CTL write skipped")
    else:
        print("WARN: CNTP_CTL block not found (already patched?)")

if handoff == "minimal":
    old_mux = (
        '\twritel_relaxed(readl_relaxed(RM_MOD_CLKSEL) | RM_TIMER_SEL, RM_MOD_CLKSEL);\n'
        '\twritel_relaxed((readl_relaxed(RM_MOD_CLKDIV) & (~0xf)) | RM_TIMER_DIV1, RM_MOD_CLKDIV);\n'
        '\n'
    )
    if old_mux in s:
        s = s.replace(old_mux, '\t/* handoff mode: timer mux/div writes skipped */\n', 1)
        print("patched board: timer mux/div writes skipped")
    else:
        print("WARN: timer mux/div block not found (already patched?)")
    # keep 'val' used so -Wunused-but-set-variable does not fire
    s = s.replace('\tint val;\n', '\tint val = 0;\n\n\t(void)val;\n', 1)

open(p, "w", encoding="utf-8", newline="").write(s)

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
  echo "handoff mode   : $HANDOFF"
  echo "compiler       : $(${CROSS}gcc --version | head -1)"
  echo "u-boot.bin size: $(stat -c %s u-boot.bin) bytes"
  echo "u-boot.bin sha256: $(sha256sum u-boot.bin | cut -d' ' -f1)"
  echo "_start         : $(grep -E '^[0-9a-f]+ +T +_start$' u-boot.map | head -1)"
  echo "__bss_end      : $(grep -E '__bss_end' u-boot.map | tail -1)"
} > "$OUT/provenance.txt"
cat "$OUT/provenance.txt"
ls -l "$OUT/u-boot.bin"
