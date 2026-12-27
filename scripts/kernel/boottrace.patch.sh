# ---------------------------------------------------------------------------
# 3c. optional early-boot USB pulse trace (BOOT_TRACE=1)
#     Every checkpoint calls zx_bt_pulse(): toggle DWC2 DCTL.SDIS (disconnect
#     700 ms, reconnect 3000 ms).  The host counts USB detach events to learn
#     how far the kernel got without a UART.  Reuses the same DWC2 register
#     the bare-metal probe stub proved (0x01500804 -> kernel VA 0xf8700804).
#     NOTE: none of these checkpoints run before zx29_map_io() has installed
#     the peripheral iotable, because 0xf8700804 is unmapped until then.
# ---------------------------------------------------------------------------
#!/usr/bin/env bash
# Applies BOOT_TRACE pulse-marker patches to a clean linux-3.4 tree.
# Called by build-kernel.sh when BOOT_TRACE=1 (SRC=<tree>).
set -euo pipefail
SRC="${SRC:?SRC not set}"
echo "== applying BOOT_TRACE=1 pulse-marker patches"
python3 - "$SRC" <<'PYEOF'
import os
import sys

src = sys.argv[1]

bt_c = r'''/*
 * zx_boottrace.c - BOOT_TRACE build only.
 *
 * Emit one USB detach/attach pulse (DWC2 DCTL.SDIS, kernel VA 0xf8700804 =
 * ZX_USB_BASE 0xf8700000 + 0x804) at each early-boot checkpoint.  The host
 * counts the disconnect events; the total equals the index of the last
 * checkpoint reached.  Requires zx29_map_io() to have run at least once
 * (all call sites are at/after zx29_map_io / paging_init).
 */
#include <linux/kernel.h>
#include <linux/io.h>
#include <asm/div64.h>

#define ZX_BT_DCTL_ADDR	0xf8700804UL
#define ZX_BT_SDIS	(1u << 1)
#define ZX_BT_OFF_MS	250	/* SDIS=1 (detach)   - fast trace mode */
#define ZX_BT_ON_MS	550	/* SDIS=0 (attach)    */

/* keep the pulse timing deterministic: mask IRQs while toggling SDIS so a
 * stray/storming interrupt cannot leave the device stuck in disconnect. */
static inline unsigned long zx_bt_irq_save(void)
{
	unsigned long f;

	asm volatile("mrs %0, cpsr\n\tcpsid i" : "=r" (f) :: "memory");
	return f;
}

static inline void zx_bt_irq_restore(unsigned long f)
{
	asm volatile("msr cpsr_c, %0" :: "r" (f) : "memory");
}

static inline unsigned long long zx_bt_cntpct(void)
{
	unsigned int lo, hi;

	asm volatile("mrrc p15, 0, %0, %1, c14" : "=r" (lo), "=r" (hi));
	return ((unsigned long long)hi << 32) | lo;
}

static unsigned int zx_bt_cntfrq(void)
{
	unsigned int v;

	asm volatile("mrc p15, 0, %0, c14, c0, 0" : "=r" (v));
	if (v == 0 || v > 200000000u)
		v = 26000000u;
	return v;
}

static void zx_bt_wait_ms(unsigned int ms)
{
	unsigned int freq = zx_bt_cntfrq();
	unsigned long long ticks = freq;
	unsigned long long t0;
	unsigned int guard = 0;

	do_div(ticks, 1000);
	ticks *= ms;
	t0 = zx_bt_cntpct();
	while (zx_bt_cntpct() - t0 < ticks) {
		if (++guard > 0x20000000u)
			break;	/* counter stopped - don't spin forever */
	}
}

/* distinctive SL2 marker: long detach (2500 ms) vs normal 700 ms */
void zx_bt_pulse_long(void)
{
	unsigned long f = zx_bt_irq_save();
	u32 v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);

	__raw_writel(v | ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(2500);
	v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);
	__raw_writel(v & ~ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(1500);
	zx_bt_irq_restore(f);
}

void zx_bt_pulse(void)
{
	unsigned long f = zx_bt_irq_save();
	u32 v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);

	__raw_writel(v | ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(ZX_BT_OFF_MS);
	v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);
	__raw_writel(v & ~ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(ZX_BT_ON_MS);
	zx_bt_irq_restore(f);
}

/* distinctive one-shot marker (~1.9s detach) for bounded-loop timeouts */
void zx_bt_pulse_rto(void)
{
	unsigned long f = zx_bt_irq_save();
	u32 v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);

	__raw_writel(v | ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(1900);
	v = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);
	__raw_writel(v & ~ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
	zx_bt_wait_ms(ZX_BT_ON_MS);
	zx_bt_irq_restore(f);
}

int zx_bt_rto_flag;
void zx_bt_rto_once(void)
{
	if (!zx_bt_rto_flag) {
		zx_bt_rto_flag = 1;
		zx_bt_pulse_rto();
	}
}

/* dump one byte (bits 31..24 of a register value) as 8 detach pulses:
 * bit=0 -> detach 250 ms, bit=1 -> detach 1500 ms, 1050 ms attached gap */
void zx_bt_dump_byte(unsigned int v)
{
	unsigned long f = zx_bt_irq_save();
	int i;

	for (i = 7; i >= 0; i--) {
		int bit = (v >> (24 + i)) & 1;
		u32 x = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);

		__raw_writel(x | ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
		zx_bt_wait_ms(bit ? 1500 : 250);
		x = __raw_readl((void __iomem *)ZX_BT_DCTL_ADDR);
		__raw_writel(x & ~ZX_BT_SDIS, (void __iomem *)ZX_BT_DCTL_ADDR);
		zx_bt_wait_ms(1050);
	}
	zx_bt_irq_restore(f);
}
'''
p = os.path.join(src, "arch/arm/mach-zx297520v3/zx_boottrace.c")
open(p, "w", encoding="utf-8", newline="\n").write(bt_c)
print("wrote", p)

mk = os.path.join(src, "arch/arm/mach-zx297520v3/Makefile")
s = open(mk, encoding="latin-1").read()
if "zx_boottrace.o" not in s:
    s = s.rstrip("\n") + "\nobj-y += zx_boottrace.o\n"
    open(mk, "w", encoding="latin-1", newline="").write(s)
    print("patched mach Makefile: + zx_boottrace.o")
else:
    print("WARN: mach Makefile already has zx_boottrace.o")

# ---- 1) io.c: right after iotable_init() inside zx29_map_io() ------------
p = os.path.join(src, "arch/arm/mach-zx297520v3/io.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    a = "void __init zx29_map_io(void)\n{\n"
    assert a in s, "io.c: zx29_map_io anchor missing"
    s = s.replace(a, "extern void zx_bt_pulse(void);\n\n" + a, 1)
    a2 = "\tiotable_init(zx29_io_desc, ARRAY_SIZE(zx29_io_desc));\n"
    assert a2 in s, "io.c: iotable_init line missing"
    s = s.replace(a2, a2 + "\tzx_bt_pulse();\t/* trace #1: peripheral iotable installed */\n", 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched io.c: pulse after iotable_init")
else:
    print("WARN: io.c already has zx_bt_pulse")

# ---- 2) board-zx297520v3.c: board_init_early() sub-steps -----------------
p = os.path.join(src, "arch/arm/mach-zx297520v3/board-zx297520v3.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    a = "static void __init board_init_early(void)\n{\n"
    assert a in s, "board file: board_init_early anchor missing"
    old = ("static void __init board_init_early(void)\n"
           "{\n"
           "\tsoftspinlock_init();\n"
           "\n"
           "\tzx29_clock_init();\n"
           "\n"
           "\tpcu_init();\n"
           "}\n")
    new = ("extern void zx_bt_pulse(void);\n\n"
           "static void __init board_init_early(void)\n"
           "{\n"
           "\tsoftspinlock_init();\n"
           "\tzx_bt_pulse();\t/* trace: after softspinlock_init */\n"
           "\n"
           "\tzx29_clock_init();\n"
           "\tzx_bt_pulse();\t/* trace: after zx29_clock_init */\n"
           "\n"
           "\tpcu_init();\n"
           "\tzx_bt_pulse();\t/* trace: after pcu_init */\n"
           "}\n")
    assert old in s, "board file: board_init_early body changed"
    s = s.replace(old, new, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched board-zx297520v3.c: 3 pulses in board_init_early")
else:
    print("WARN: board file already has zx_bt_pulse")

# ---- 3) arch/arm/kernel/setup.c: after paging_init() ---------------------
p = os.path.join(src, "arch/arm/kernel/setup.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    a = "\tpaging_init(mdesc);\n"
    assert s.count(a) == 1, "setup.c: paging_init(mdesc) not unique"
    s = s.replace(a, a + "\tzx_bt_pulse();\t/* trace: after paging_init */\n", 1)
    h = "void __init setup_arch(char **cmdline_p)\n{\n"
    assert h in s, "setup.c: setup_arch anchor missing"
    s = s.replace(h, "extern void zx_bt_pulse(void);\n\n" + h, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched kernel/setup.c: pulse after paging_init")
else:
    print("WARN: setup.c already has zx_bt_pulse")

# ---- 4) init/main.c: start_kernel checkpoints ----------------------------
p = os.path.join(src, "init/main.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    h = "asmlinkage void __init start_kernel(void)\n{\n"
    assert h in s, "main.c: start_kernel anchor missing"
    inc = "#include <linux/init.h>\n"
    assert s.count(inc) == 1, "main.c: init.h include anchor count %d" % s.count(inc)
    s = s.replace(inc, inc + "\nextern void zx_bt_pulse(void);\n", 1)
    marks = [
        ("\tsetup_arch(&command_line);\n", "after setup_arch"),
        ("\ttrap_init();\n\tmm_init();\n", "after mm_init"),
        ("\tsched_init();\n", "after sched_init"),
        ("\tinit_IRQ();\n", "after init_IRQ"),
        ("\ttime_init();\n", "after time_init"),
        ("\tearly_boot_irqs_disabled = false;\n\tlocal_irq_enable();\n", "after local_irq_enable"),
        ("\tkmem_cache_init_late();\n", "after kmem_cache_init_late"),
        ("\tconsole_init();\n", "around console_init"),
    ]
    for anchor, label in marks:
        cnt = s.count(anchor)
        assert cnt == 1, "main.c: anchor %r count %d" % (label, cnt)
        if label == "around console_init":
            rep = ("\tzx_bt_pulse();\t/* trace: before console_init */\n"
                   + anchor +
                   "\tzx_bt_pulse();\t/* trace: after console_init */\n")
        else:
            rep = anchor + "\tzx_bt_pulse();\t/* trace: %s */\n" % label
        s = s.replace(anchor, rep, 1)
        print("patched main.c:", label)
    extra = [
        ("\tsched_clock_init();\n", "after sched_clock_init"),
        ("\tcalibrate_delay();\n", "after calibrate_delay"),
        ("\trcu_scheduler_starting();\n", "RS1 entered rest_init"),
        ("\twait_for_completion(&kthreadd_done);\n", "KI0 kthreadd ready"),
        ("\tdo_pre_smp_initcalls();\n", "KIA after pre_smp_initcalls"),
        ("\tdo_basic_setup();\n", "KI1 after do_basic_setup"),
        ("\tif (sys_open((const char __user *) \"/dev/console\", O_RDWR, 0) < 0)\n"
         "\t\tprintk(KERN_WARNING \"Warning: unable to open an initial console.\\n\");\n",
         "KIB after console open"),
        ("\t\tprepare_namespace();\n", "KI2 after prepare_namespace"),
        ("\tinit_post();\n", "KI3 before init_post"),
    ]
    for anchor, label in extra:
        cnt = s.count(anchor)
        assert cnt == 1, "main.c extra: anchor %r count %d" % (label, cnt)
        s = s.replace(anchor, anchor + "\tzx_bt_pulse();\t/* trace: %s */\n" % label, 1)
        print("patched main.c extra:", label)
    open(p, "w", encoding="latin-1", newline="").write(s)
else:
    print("WARN: main.c already has zx_bt_pulse")

# ---- 5) pcu.c: sub-step pulses inside pcu_init / pcu_int_set_type --------
p = os.path.join(src, "arch/arm/mach-zx297520v3/pcu.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    hdr_old = ('void pcu_int_set_type(PCU_INT_INDEX pcu_index,unsigned int type)\n'
               '{\n')
    hdr_new = ('void pcu_int_set_type(PCU_INT_INDEX pcu_index,unsigned int type)\n'
               '{\n'
               '\textern void zx_bt_pulse(void);\n'
               '\tstatic int zx_bt_stage;\n')
    assert hdr_old in s, "pcu.c: pcu_int_set_type header anchor missing"
    s = s.replace(hdr_old, hdr_new, 1)
    old = ('\tpcu_split_int_type(type, &level, &pol);\n'
           '\t\n'
           '\treg_spin_lock();\n'
           '    /* set level*/\n'
           '\tzx_wrie_bit(pcu_info[index].int_type_reg.reg_addr, \n'
           '\t\t\t\tpcu_info[index].int_type_reg.reg_bit_offset,\n'
           '\t\t\t\tlevel); \n'
           '\t\n'
           '\t/* set polarity */\n'
           '\tzx_wrie_bit(pcu_info[index].int_pol_reg.reg_addr,\n'
           '\t\t\t\tpcu_info[index].int_pol_reg.reg_bit_offset, \n'
           '\t\t\t\tpol);\n'
           '\treg_spin_unlock();\n'
           '\n'
           '    pcu_int_clear(pcu_index);\t\n'
           '}\t\n')
    new = ('\tpcu_split_int_type(type, &level, &pol);\n'
           '\tif (!zx_bt_stage) zx_bt_pulse();\t/* pcu A: before reg_spin_lock */\n'
           '\t\n'
           '\treg_spin_lock();\n'
           '\tif (!zx_bt_stage) zx_bt_pulse();\t/* pcu B: lock acquired */\n'
           '    /* set level*/\n'
           '\tzx_wrie_bit(pcu_info[index].int_type_reg.reg_addr, \n'
           '\t\t\t\tpcu_info[index].int_type_reg.reg_bit_offset,\n'
           '\t\t\t\tlevel); \n'
           '\t\n'
           '\t/* set polarity */\n'
           '\tzx_wrie_bit(pcu_info[index].int_pol_reg.reg_addr,\n'
           '\t\t\t\tpcu_info[index].int_pol_reg.reg_bit_offset, \n'
           '\t\t\t\tpol);\n'
           '\tif (!zx_bt_stage) zx_bt_pulse();\t/* pcu C: after bit writes */\n'
           '\treg_spin_unlock();\n'
           '\tif (!zx_bt_stage) zx_bt_pulse();\t/* pcu D: after unlock */\n'
           '\n'
           '    pcu_int_clear(pcu_index);\t\n'
           '\tif (!zx_bt_stage) { zx_bt_pulse(); zx_bt_stage = 1; }\t/* pcu E: set_type done */\n'
           '}\t\n')
    assert old in s, "pcu.c: pcu_int_set_type anchor missing"
    s = s.replace(old, new, 1)

    old = ('void __init pcu_init(void)\n'
           '{\n'
           '\tint i = 0;\n'
           '\t\n'
           '    pr_info("[PCU] PCU_INIT begin.\\n");\n'
           '\n'
           '\t/*set default int type/pol, and clear fake int*/\n'
           '\tfor(i=0; i<ARRAY_SIZE(pcu_info); i++)\n'
           '\t{\n'
           '\t\tif(!irq_type_valid(pcu_info[i].irq_type))\n'
           '\t\t\tcontinue;\n'
           '\t\t\n'
           '\t\tpcu_int_set_type(pcu_info[i].index, pcu_info[i].irq_type);\n'
           '\t}\n'
           '\n'
           '\tpm_pcu_init();\n'
           '\n'
           '    pr_info("[PCU] PCU_INIT end.\\n");\n'
           '}\n')
    new = ('void __init pcu_init(void)\n'
           '{\n'
           '\textern void zx_bt_pulse(void);\n'
           '\tint i = 0;\n'
           '\t\n'
           '    pr_info("[PCU] PCU_INIT begin.\\n");\n'
           '\tzx_bt_pulse();\t/* pcu F: entered pcu_init */\n'
           '\n'
           '\t/*set default int type/pol, and clear fake int*/\n'
           '\tfor(i=0; i<ARRAY_SIZE(pcu_info); i++)\n'
           '\t{\n'
           '\t\tif(!irq_type_valid(pcu_info[i].irq_type))\n'
           '\t\t\tcontinue;\n'
           '\t\t\n'
           '\t\tpcu_int_set_type(pcu_info[i].index, pcu_info[i].irq_type);\n'
           '\t}\n'
           '\tzx_bt_pulse();\t/* pcu G: loop finished */\n'
           '\n'
           '\tpm_pcu_init();\n'
           '\tzx_bt_pulse();\t/* pcu H: pm_pcu_init done */\n'
           '\n'
           '    pr_info("[PCU] PCU_INIT end.\\n");\n'
           '}\n')
    assert old in s, "pcu.c: pcu_init anchor missing"
    s = s.replace(old, new, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched pcu.c: pcu_init/pcu_int_set_type sub-step pulses")
else:
    print("WARN: pcu.c already has zx_bt_pulse")
# ---- 6) spinlock.c: pulses inside _hw_spin_lock / reg_spin_lock -----------
p = os.path.join(src, "arch/arm/mach-zx297520v3/spinlock.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    old = ('#include <linux/delay.h>\n'
           '#define\tUSE_HW_SPINLOCK\t\t\t\t1\n')
    new = ('#include <linux/delay.h>\n'
           'extern void zx_bt_pulse(void);\n'
           'extern void zx_bt_pulse_long(void);\n'
           'extern void zx_bt_dump_byte(unsigned int);\n'
           '#define\tUSE_HW_SPINLOCK\t\t\t\t1\n')
    assert old in s, "spinlock.c: include anchor missing"
    s = s.replace(old, new, 1)
    old = ('   while(ioread32(hwlock_regs[hwid])&0x1);\n'
           '   tmp = ioread32(hwlock_regs[hwid]);\n'
           '   tmp &= 0x00ffffff;\n')
    new = ('   { static int zx_sl1; if (!zx_sl1) { zx_sl1 = 1; zx_bt_pulse(); } }\t/* SL1 entered */\n'
           '   { static int zx_sl_dumpn; if (zx_sl_dumpn < 3) { unsigned int v = ioread32(hwlock_regs[hwid]); if (v & 1) { zx_sl_dumpn++; zx_bt_dump_byte(v); } } }\t/* dump top byte while lock busy */\n'
           '   /* BYPASS: never wait for bit0 to clear (hw lock regs read bit0=1) */\n'
           '   { static int zx_sl3; if (!zx_sl3) { zx_sl3 = 1; zx_bt_pulse(); } }\t/* SL3 (no wait) */\n'
           '   tmp = ioread32(hwlock_regs[hwid]);\n'
           '   { static int zx_sl3b; if (!zx_sl3b) { zx_sl3b = 1; zx_bt_pulse(); } }\t/* SL3B second read ok */\n'
           '   tmp &= 0x00ffffff;\n')
    assert old in s, "spinlock.c: _hw_spin_lock loop anchor missing"
    s = s.replace(old, new, 1)
    old = ('   iowrite32(tmp, hwlock_regs[hwid]);\n'
           '\n'
           '}\n')
    new = ('   iowrite32(tmp, hwlock_regs[hwid]);\n'
           '   { static int zx_sl4; if (!zx_sl4) { zx_sl4 = 1; zx_bt_pulse(); } }\t/* SL4 owner written */\n'
           '\n'
           '}\n')
    assert old in s, "spinlock.c: _hw_spin_lock tail anchor missing"
    s = s.replace(old, new, 1)
    old = ('void reg_spin_lock(void)\n'
           '{\n'
           '   _hw_spin_lock(REGLOCK_HWLOCK);\n'
           '    softlock_desc[REG_SFLOCK]->owner = SELF_CORE_ID;\n'
           '}\n')
    new = ('void reg_spin_lock(void)\n'
           '{\n'
           '   _hw_spin_lock(REGLOCK_HWLOCK);\n'
           '   { static int zx_sl5; if (!zx_sl5) { zx_sl5 = 1; zx_bt_pulse(); } }\t/* SL5 lock held */\n'
           '    softlock_desc[REG_SFLOCK]->owner = SELF_CORE_ID;\n'
           '   { static int zx_sl6; if (!zx_sl6) { zx_sl6 = 1; zx_bt_pulse(); } }\t/* SL6 owner stored */\n'
           '}\n')
    assert old in s, "spinlock.c: reg_spin_lock anchor missing"
    s = s.replace(old, new, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched spinlock.c: SL1..SL6 pulses in _hw_spin_lock/reg_spin_lock")
else:
    print("WARN: spinlock.c already has zx_bt_pulse")
# ---- 7) zx29_timer.c: pulses inside zx29_timer_init / resources_init ------
import re as _re
p = os.path.join(src, "drivers/clocksource/zx29_timer.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    hdr_anchor = "#include <linux/seq_file.h>\n"
    assert hdr_anchor in s, "zx29_timer.c: seq_file include anchor missing"
    s = s.replace(hdr_anchor, hdr_anchor + "\nextern void zx_bt_pulse(void);\n", 1)
    for ck, tag in (("cs_pclk","R1"), ("ce_pclk","R2"), ("cd_pclk","R3")):
        pat = r"(\tclk_prepare_enable\(%s\);[^\n]*\n)" % ck
        s2, n = _re.subn(pat, r"\1\tzx_bt_pulse();\t/* " + tag + " enabled */\n", s, count=1)
        assert n == 1, "zx29_timer.c: clk_prepare_enable anchor missing: " + ck
        s = s2
    old = "void __init zx29_timer_init(void)\n{\n\t\n"
    new = ("void __init zx29_timer_init(void)\n{\n"
           "\tzx_bt_pulse();\t/* T0 entered zx29_timer_init */\n\t\n")
    assert old in s, "zx29_timer.c: init header anchor missing"
    s = s.replace(old, new, 1)
    for call, tag in (("zx29_timer_resources_init", "T1 resources done"),
                      ("zx29_clockevent_init", "T2 clockevent done"),
                      ("zx29_clocksource_init", "T3 clocksource done"),
                      ("zx29_clockdelay_init", "T4 clockdelay done"),
                      ("zx29_pm_timer_init", "T5 pm timer done")):
        pat = r"(\t" + call + r"\(\);\n)"
        s2, n = _re.subn(pat, r"\1\tzx_bt_pulse();\t/* " + tag + " */\n", s, count=1)
        assert n == 1, "zx29_timer.c: call anchor missing: " + call
        s = s2
    # CS1..CS10: sub-steps inside zx29_clocksource_init()
    for pat, tag in (
        (r"(\tclk_set_rate\(cs_wclk, SOURCE_CLOCK_RATE\);\n)", "CS1 after clk_set_rate"),
        (r"(\tclk_prepare_enable\(cs_wclk\);[^\n]*\n)", "CS2 after clk_prepare_enable"),
        (r"(\tpr_info\(\"cs_wclk=[^\n]*\n)", "CS3 after pr_info"),
        (r"(\ttimer_set_load\(CLOCKSOURCE_BASE, 0x7fffffff\);\n)", "CS4 after timer_set_load"),
        (r"(\ttimer_set_mode\(CLOCKSOURCE_BASE, true\);\n)", "CS5 after timer_set_mode"),
        (r"(\ttimer_start\(CLOCKSOURCE_BASE\);\n)", "CS6 after timer_start"),
        (r"([ \t]*ret = clocksource_register_hz\(&timer_clksrc, SOURCE_CLOCK_RATE\);[^\n]*\n)", "CS7 after clocksource_register_hz"),
        (r"(\tsetup_sched_clock\(zx29_sched_clock_read[^\n]*\n)", "CS8 after setup_sched_clock"),
        (r"(\tregister_syscore_ops\(&zx29_clocksource_syscore_ops\);\n)", "CS9 after register_syscore_ops"),
        (r"(\tpersistent_clock_procfs\(\);\n)", "CS10 after persistent_clock_procfs")):
        num = tag.split(" ")[0][2:]
        rep = (r"\1\t{ static int zx_cs" + num + "; if (!zx_cs" + num +
               ") { zx_cs" + num + " = 1; zx_bt_pulse(); } }\t/* " + tag + " */\n")
        s2, n = _re.subn(pat, rep, s, count=1)
        assert n == 1, "zx29_timer.c: clocksource_init anchor missing: " + tag
        s = s2
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched zx29_timer.c: T0..T5 + R1..R3 + CS1..CS10 pulses")
else:
    print("WARN: zx29_timer.c already has zx_bt_pulse")

# ---- 8) clk-zx297520v3.c: pulses inside zx297520v3_clk_enable ------------
p = os.path.join(src, "drivers/clk/zte/clk-zx297520v3.c")
s = open(p, encoding="latin-1").read()
if "zx_bt_pulse" not in s:
    hdr = "static int zx297520v3_clk_enable(struct clk_hw *hw)\n{\n"
    assert hdr in s, "clk.c: clk_enable header anchor missing"
    s = s.replace(hdr, "extern void zx_bt_pulse(void);\n\n" + hdr, 1)
    old = ("    regaddr = zx29clk->clk_en_reg.reg_addr;\n"
           "\n"
           "\thw_spin_lock(CLK_HWLOCK);\n"
           "\tdata=ioread32(regaddr);\n"
           "\tdata |= 1<<zx29clk->clk_en_reg.reg_bit_offset;\n"
           "\tiowrite32(data,regaddr);\n"
           "\thw_spin_unlock(CLK_HWLOCK);\n")
    new = ("    regaddr = zx29clk->clk_en_reg.reg_addr;\n"
           "\t{ static int zx_ce0; if (!zx_ce0) { zx_ce0 = 1; zx_bt_pulse(); } }\t/* CE0 clk_enable before lock */\n"
           "\n"
           "\thw_spin_lock(CLK_HWLOCK);\n"
           "\t{ static int zx_ce1; if (!zx_ce1) { zx_ce1 = 1; zx_bt_pulse(); } }\t/* CE1 clk_enable lock held */\n"
           "\tdata=ioread32(regaddr);\n"
           "\t{ static int zx_ce2; if (!zx_ce2) { zx_ce2 = 1; zx_bt_pulse(); } }\t/* CE2 clk_enable after read */\n"
           "\tdata |= 1<<zx29clk->clk_en_reg.reg_bit_offset;\n"
           "\tiowrite32(data,regaddr);\n"
           "\t{ static int zx_ce3; if (!zx_ce3) { zx_ce3 = 1; zx_bt_pulse(); } }\t/* CE3 clk_enable after write */\n"
           "\thw_spin_unlock(CLK_HWLOCK);\n"
           "\t{ static int zx_ce4; if (!zx_ce4) { zx_ce4 = 1; zx_bt_pulse(); } }\t/* CE4 clk_enable after unlock */\n")
    assert old in s, "clk.c: clk_enable body anchor missing"
    s = s.replace(old, new, 1)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched clk-zx297520v3.c: CE0..CE4 pulses in clk_enable")
else:
    print("WARN: clk-zx297520v3.c already has zx_bt_pulse")

# ---- 9) mach/timex.h: bound the timer refresh ACK polling loops -----------
# timer_set_load()/timer_set_mode() call refresh_*_reg() which spins until
# (ACK_REG>>4)&0xf == REFRESH_REG&0xf.  Observed boot stalls right after
# "T2 clockevent done" i.e. inside zx29_clocksource_init -> timer_set_load().
# Cap the polling; a one-shot "RTO" pulse marks that a timeout happened.
p = os.path.join(src, "arch/arm/mach-zx297520v3/include/mach/timex.h")
s = open(p, encoding="latin-1").read()
if "zx_bt_rto_once" not in s:
    hdr = "#include <mach/iomap.h>\n"
    assert hdr in s, "timex.h: iomap include anchor missing"
    s = s.replace(hdr, hdr + "extern void zx_bt_rto_once(void);\n", 1)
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
           "\t\tif (++zx_rg > 20000) { zx_bt_rto_once(); break; }\n"
           "\t} }\n")
    n = s.count(old)
    assert n == 3, "timex.h: refresh loop count %d" % n
    s = s.replace(old, new)
    open(p, "w", encoding="latin-1", newline="").write(s)
    print("patched timex.h: bounded refresh ACK loops (3x) + RTO marker")
else:
    print("WARN: timex.h already has zx_bt_rto_once")
PYEOF
