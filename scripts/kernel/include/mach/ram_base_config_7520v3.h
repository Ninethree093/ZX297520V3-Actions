/*
 * ram_base_config_7520v3.h
 *
 * DDR / shared-memory layout for ZX297520V3 (UZ901, 8M SPI NOR).
 *
 * Upstream repo only carries a dangling symlink for this file
 * (arch/arm/mach-zx297520v3/include/mach/ram_base_config_7520v3.h ->
 *  ../../../../../../../../../pub/project/zx297520v3/include/infra/...),
 * so the values below were reconstructed from:
 *
 *   - stock kernel Image: zx29_io_desc[] map table
 *       DDR_MODEM  virt 0xfc000000  phys 0x20300000  len 0x140000
 *       (no DDR_CAPBUF entry -> DDR_BASE_LEN_CAP_BUF == 0)
 *     ZX_DDR_PHYCODE_BASE = ZX29_ADDR(0x3d00000) and
 *     ZX_DDR_MODEM_BASE   = ZX_DDR_PHYCODE_BASE + ZX_DDR_PHYCODE_SIZE
 *       -> PHYCODE virt 0xfbd00000, MODEM virt 0xfc000000
 *       -> LEN_PHY = 0x300000, PHYCODE phys = 0x20300000 - 0x300000
 *   - stock /proc/iomem: System RAM 0x20440000 - 0x21ffffff (27.75 MiB)
 *     -> PLAT_PHYS_OFFSET (DDR_BASE_AP_ADDR_PA) = 0x20440000
 *   - stock /proc/meminfo: MemTotal 22116 kB
 *     27.75 MiB - 22116 kB leaves only the kernel image itself, so the
 *     DMA/ICP/TOOL/PSM shared buffers are NOT inside the AP System RAM;
 *     they are placed above 0x22000000 (the AP window ends there).
 */
#ifndef __RAM_BASE_CONFIG_7520V3_H__
#define __RAM_BASE_CONFIG_7520V3_H__

/* AP view of DDR: 0x20440000 .. 0x22000000 (27.75 MiB) */
#define DDR_BASE_AP_ADDR_PA         0x20440000
#define DDR_BASE_ADDR               0x20440000
#define DDR_BASE_LEN_AP             0x01BC0000

/* CAP (system capture) view - not used by the UFI build */
#define DDR_BASE_CAP_ADDR_PA        0x20440000
#define DDR_BASE_LEN_CAP            0

/* modem code region (phycode), 3 MiB, virtual 0xf8000000 + 0x3d00000 */
#define DDR_BASE_PHYCODE_ADDR_PA    0x20000000
#define DDR_BASE_LEN_PHY            0x00300000

/* modem LTE data + ramdump region, 1.25 MiB, virtual 0xfc000000 */
#define DDR_BASE_MODEM_ADDR_PA      0x20300000
#define DDR_BASE_LEN_LTE_DATA       0x00140000
#define DDR_BASE_LEN_RAMDUMP        0

/* capture buffer - disabled in stock kernel (ZX_DDR_CAPBUF_SIZE == 0) */
#define DDR_BASE_CAPBUF_ADDR_PA     0x22000000
#define DDR_BASE_LEN_CAP_BUF        0

/* shared buffers, outside the AP System RAM window */
#define DDR_BASE_ADDR_DRV           0x22000000   /* DMA RAM, 1 MiB */
#define DDR_BASE_LEN_DRV            0x00100000

#define DDR_BASE_ADDR_AP_CP_SHAREBUF 0x22100000
#define DDR_BASE_LEN_AP_CP_SHAREBUF  0x00100000
#define ICP_CAP_BUF_ADDR            0x22100000
#define ICP_CAP_BUF_ADDR_PA         0x22100000
#define ICP_CAP_BUF_LEN             0x00100000

#define DDR_BASE_ADDR_TOOL_ICP      0x22200000
#define DDR_BASE_LEN_TOOL_ICP       0x00100000
#define TOOL_CAP_BUF_ADDR           0x22200000
#define TOOL_CAP_BUF_ADDR_PA        0x22200000
#define TOOL_CAP_BUF_LEN            0x00100000

#define DDR_BASE_ADDR_PSM           0x22300000   /* power management, 768 KiB */
#define DDR_BASE_LEN_PSM            0x000C0000

#endif /* __RAM_BASE_CONFIG_7520V3_H__ */
