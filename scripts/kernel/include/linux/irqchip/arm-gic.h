/*
 * include/linux/irqchip/arm-gic.h
 *
 * Linux 3.4 keeps the GIC register definitions in
 * arch/arm/include/asm/hardware/gic.h; the vendor tree was written against
 * a newer layout that has <linux/irqchip/arm-gic.h>.  Forward to the 3.4
 * header.
 */
#ifndef __LINUX_IRQCHIP_ARM_GIC_H
#define __LINUX_IRQCHIP_ARM_GIC_H

#include <asm/hardware/gic.h>

#endif
