/*
 * arch/arm/mach-zx297520v3/include/mach/clock.h
 *
 * Missing in the mainline tree.  The ZX297520V3 uses the common clock
 * framework (drivers/clk/zte/clk.c) with the ZTE specific
 * clk_set_auto_gate() extension; the mach-zx297510 copy defines its own
 * struct clk_ops which clashes with <linux/clk-provider.h>, so keep this
 * one minimal.
 */
#ifndef CLOCK_H
#define CLOCK_H

#include <linux/types.h>
#include <linux/clk.h>
#include <linux/clkdev.h>

struct clk;

extern int clk_set_auto_gate(struct clk *clk, bool enable);

#endif /* CLOCK_H */
