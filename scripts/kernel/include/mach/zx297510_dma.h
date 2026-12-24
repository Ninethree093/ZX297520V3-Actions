/*
 * arch/arm/mach-zx297520v3/include/mach/zx297510_dma.h
 *
 * Missing in the mainline tree.  On ZX297520V3 the DMA enums/structs
 * (dma_peripheral_id, dma_channel_def, DMA_CHANNEL_CONFIG, ...) already live
 * in <mach/dma.h> - copying the v2 header would clash with it.
 *
 * Only the legacy SD channel name is still referenced by the dw-mmc host
 * driver, and it is immediately overwritten with host->channel_id_tx/rx,
 * so any dma_peripheral_id value will do.
 */
#ifndef _MACH_ZX297510_DMA_H
#define _MACH_ZX297510_DMA_H

#include <mach/dma.h>

#ifndef DMAC0_CH_SD0_TX
#define DMAC0_CH_SD0_TX DMA_CH_MEMORY
#endif

#endif /* _MACH_ZX297510_DMA_H */
