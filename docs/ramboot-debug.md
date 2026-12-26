# UZ901 RAM 引导真机排障记录（2026-12-26）

> 目标：不写 flash，用 mainline U-Boot 作 stage2，把自编/原厂 3.4.110-rt140 内核经 USB
> `loady` 传入 DDR 并 `bootm`，验证自编内核是否能启动。
> 结论状态：**仍在排障**。截至 2026-12-26 20:50，已完成 GIC-skip 基线与全部 handoff 变体
> （`full` / `no-actlr` / `no-arch-timer` / `minimal`）的真机对照：**早期寄存器写入均非根因**，
> 交接后内核仍无任何输出；`minimal` 下 U-Boot 自身 USB 控制台打不开（timer mux/div 不能省）。
> 下一步需 `ttyS1` 串口日志或裸机 stub 观察。

## 1. 测试链路与安全边界

```
短接 BOOT+1.8V 上电 → BootROM DL1 (19d2:0256)
  → openloader (SRAM 0x82000)
  → mainline U-Boot (DDR 0x21DF0000，USB ACM 1337:0042)
  → loady 0x21000000 + YMODEM 发送 uImage
  → bootm 0x21000000 (uImage load/ep = 0x20448000)
```

- 全程只写 DDR，**不调用 `/flash_step`，不擦写 SPI NOR**；挂死后拔 USB 断电重上电即回原厂系统。
- 已有整片备份 `backup_8M.bin`（8,388,608 B，sha256 `67402c3d79f56452cf78b7b7ddc84ac4df652ec21a6453c258f56149a087d3a0`）。
- 测过的内核：
  - 自编内核 `uImage_boot.bin`（5,016,868 B：64B uImage + 5,016,804 B Image）；
  - 调试内核 `uImage_dbg.bin`（4,854,756 B，sha256 `e7a8d4f3225e5059064f46ce31421f4186e0f9efab8e4fe9aa714b86ea9b84d1`，USB ACM `0525:a4a7` + 128KB printk 环形缓冲）；
  - 原厂对照 `stock_uImage.bin`（5,788,404 B，sha256 `8b15e9099aad8c94754d51a78f66966938636d8f5f0dea608ce2548ac2e715f1`，从 imagefs `cpuap_all.bin` 还原，CRC 通过）。

## 2. 现象

每一轮 YMODEM 传输与 `bootm` 均成功（U-Boot 打印 `Starting kernel ...`），但随后：

- 主机上 U-Boot 的 `1337:0042`（COM27）一直存在，设备无 USB 重枚举；
- 没有出现调试内核的 `0525:a4a7` 日志串口，也没有原厂系统的 `19d2:0581`/RNDIS/热点；
- 用**原厂内核**跑同一流程结果完全相同 → 问题不在自编内核，而在 U-Boot 交接状态。

## 3. 逐项排查时间线

| 轮次 | 假设/根因 | 修复与产物 | 结果 |
|---|---|---|---|
| 1（12-25） | 先按常规 RAM boot 尝试 | 初始 U-Boot `u-boot.bin` 333,560 B（sha256 `d3600d45…d927`），run `51732168151` / `51744280097` | bootm 成功，`Starting kernel` 后无反应 |
| 2 | **ATAG 写到地址 0**：mainline U-Boot 未设 `gd->bd->bi_boot_params`，bootm 把 ATAG 写到 0、r2=0；3.4 内核 `setup_machine_tags` 回退 `PAGE_OFFSET+atag_offset=0xc0000100` 读不到 `ATAG_CORE` → 无内存/无 cmdline 静默早挂 | 原厂 `load.c`：`bi_boot_params=(entry-0x8000)+0x100=0x20440100`。commit `0a4f9086`，run `51739306269`，u-boot 333,664 B sha256 `fb80d010…03e4` | 仍无输出 |
| 3 | **ATAG_MEM 起点低于 PHYS_OFFSET**：厂商内核 `PLAT_PHYS_OFFSET=DDR_BASE_AP_ADDR_PA=0x20440000`，可用 RAM `0x20440000+0x01BC0000=0x22000000`；`0x20000000~0x20440000` 是 PHYCODE/MODEM 共享 DDR；mainline 传 `0x20000000+0x2000000` | `board_prep_linux()` 覆盖 ATAG_CORE（flags=1/pagesize=0x1000）与 ATAG_MEM（`0x20440000+0x01BC0000`）并打印 ATAG dump。commit `11128936`，run `51887567757`，u-boot 334,040 B sha256 `42250f39…d505` | ATAG dump 已正确，仍无输出 |
| 4（对照） | 用原厂内核排除自编内核问题 | 从 imagefs 还原 `stock_uImage.bin`（sha256 `8b15e909…`），同一 U-Boot/RAM 引导 | 同样无任何 USB 重枚举 → 确认问题在 U-Boot 交接 |
| 5 | **TTBCR.EAE 残留**：mainline U-Boot 开 `CONFIG_ARMV7_LPAE=y`，疑留长描述符模式给非 LPAE 内核 | `cleanup_before_linux_select()` 前写 `TTBCR=0`。commit `dc1bb20d`，run `51889725672`，u-boot 334,040 B sha256 `34adb746…0ad6af` | 后核对 `proc-v7-2level.S` 的 `v7_ttb_setup` 自己会写 TTBCR=0 → 无害但**非根因** |
| 6 | **交接待机不一致**：mainline `bootm` 调 `dm_remove_devices_active()` 会 remove USB gadget/串口/时钟，改掉硬件状态 | 去掉该调用；跳转前打印 SCTLR/TTBCR/TTBR0/1/DACR/VBAR/CPACR/MIDR、r2/`[r2]`/`[ep]`、hwlock `0x01306170..7c` 并清 bit0。commit `84a02939`，run `51892090005`，u-boot 334,504 B sha256 `5468deeb…649a` | 仍无输出 |
| 7 | **VBAR 残留**：厂商内核用高向量（SCTLR.V=1）且从不写 VBAR；mainline U-Boot 的 VBAR 仍指向 U-Boot 向量表 | 跳转前恢复 VBAR=`0xFFFF0000` 并打印。本地 `u-boot_vbar.bin` 334,576 B sha256 `623513e41baffeed0f02df52b110db13c765066f4bf395d8ab541c5e19895ac0` | 日志确认 `VBAR restored to ffff0000` 生效，仍无输出 |
| 8（最新） | **GIC 安全初始化改写状态**：`zx_gic_secure_setup()` 写 `GICD_CTLR=ARE_NS|DS`、SCR_EL3.NS=1、ICC_SRE、PPI 模式；厂商 3.4 内核是 GICv2 风格驱动（GICD `0xF2000000`、GICC `0x02900000`，只写 `GICD_CTLR=1`）。`DS=1` 时 `ARE_NS` 为 RAO/WI，厂商驱动回不到 legacy 路由 → 定时器 IRQ 到不了 CPU，疑死在 `local_irq_enable()` 之后的 `calibrate_delay()` | 注释掉 `zx_gic_secure_setup()` 调用（`board_early_init_f`），跳转前打印 `zx pre-jump: GICD_CTLR=...`。commit `f2dd873`，run `51896207087`，u-boot 334,520 B sha256 `07d2d1afb6f870431753331ad647013ae9de9da13e8983201650221d6153899a` | **仍无内核输出**：`GICD_CTLR=00000000`，`Starting kernel ...` 后 75 s 无 USB 重枚举（见 4.2 第 9 轮） |

注：第 1 轮完整调试内核（带 `0525:a4a7` USB ACM 日志）在 12-25 构建（run `51744280097`），此后各轮均用同一
`uImage_dbg.bin` 或 `stock_uImage.bin` 测试。硬件实测 MIDR=`0x410fd034` → **Cortex-A53 r0p4**（此前文档误写
为 Cortex-A7，已更正），运行在 AArch32、无 EL2、无 VFP/NEON，硬件为 GICv3（见内核文档
<https://docs.kernel.org/arch/arm/zte/zx297520v3.html>）。

## 4. 最新假设：GIC 初始化是否已彻底跳过（源码核对）

结论：**针对 `GICD_CTLR` / `SCR_EL3` / `ICC_SRE` 的改写，跳过 `zx_gic_secure_setup()` 在源码与链接层面是彻底的**，
但仍有其他非 GIC 的早期状态差异需要注意。

已核对（`fw/work/uboot_ml`，源头 `zx297520v3-mainline/u-boot-mainline` `ea6aa8e9`）：

- `board/zx/zx297520v3/gic_init.S` 的 `zx_gic_secure_setup()` 是全树**唯一**写
  `GICD_CTLR`（`0xF2000000`）、`SCR_EL3.NS`（`c1,c1,0`）、`ICC_SRE_EL1/EL2/EL3`（`c12`）
  和 `0xF22020a8/ac` PPI 模式的地方；其唯一调用点 `board_early_init_f()` 已注释，因此该函数无引用，
  `u-boot.map` 中 `board/zx/zx297520v3/gic_init.o` 的 `.text`（0x6c 字节）位于
  **Discarded input sections**（链接 `--gc-sections` 已把这段代码整体丢弃，最终二进制里不存在 GIC 设置代码）。
- 当前 `configs/zx297520v3_defconfig` **没有** `CONFIG_GICV3`、`CONFIG_ARMV7_NONSEC`、`CONFIG_ARMV7_VIRT`；
  `u-boot.map` 中只有 `board/zx/zx297520v3/gic_init.o`（代码未被调用）与 `do_irq`，没有
  `drivers/irq/gic-v3`、`nonsec_virt.S`、`virt-v7.c` 的目标文件；`armv7_boot_nonsec()` 在未定义
  `CONFIG_ARMV7_NONSEC` 时直接返回 false，`armv7_init_nonsec()`/`_do_nonsec_entry` 不会执行。
- 原厂 U-Boot（`zx297520v3-mainline/u-boot`，2011 版）`include/configs/zx297520v3.h` 里
  `CONFIG_USE_IRQ=0`，其 `gic_dist_init()`/`gic_cpu_init()` 不编译；`lowlevel_init.S` 也不触碰
  GIC/SCR/ICC，所以厂商内核期待的是 BootROM 留下的 legacy 状态。

**仍需在真机确认**：新一轮 bootm 前打印的 `zx pre-jump: GICD_CTLR=...` 应为无 `ARE_NS(bit4)`/`DS(bit6)`
的值（BootROM 默认通常为 0 或 1）。若仍带 `ARE_NS`/`DS`，说明还有其他代码写入了它，需要继续追查。

### 4.1 若 GIC 跳过仍无效，剩余差异排查顺序

`board_early_init_f()` 仍在做的事（原厂 U-Boot 不做或做得不同）：

1. `RM_MOD_CLKSEL`/`RM_MOD_CLKDIV` 选 26MHz 定时器源并设分频（原厂自己的 `timer_init()` 也做类似设置，
   但原厂 U-Boot 运行 timer 时改的是同一组寄存器）。
2. 写 `CNTFRQ=26MHz`（`c14,c0,0`）并置 `CNTP_CTL=1`（`c14,c2,1`，使能物理定时器）。
3. `ACTLR` 写位：`c1,c1,2` 的 bit10|bit11、`c1,c1,0` 的 bit10（原厂 U-Boot 未见对应写入）。
4. SCTLR/缓存/MMU、VBAR 等由通用 `cleanup_before_linux()` 处理；TTBCR 已核对厂商会自行清零。

建议优先级：

1. 先看 `zx pre-jump: GICD_CTLR` 与其余 `zx pre-jump:` 打印，确认新 U-Boot 交接状态与 12-26 前一致（除 GIC 外）。
2. **接入 1.8V USB-TTL 到主板 UART 焊盘（`ttyS1`，1.8V TTL，不可用 5V）** 抓内核串口日志——这是目前
   最快看到内核卡点的方式；或给调试内核加 UART 早期输出（`earlyprintk`/DEBUG_LL 级别）。
3. 若仍无输出，用 `build-uboot.sh` 的 **handoff 变体**逐个排除 `board_early_init_f()` 的写入（均保留
   GIC 跳过、VBAR 恢复、ATAG/PHYS_OFFSET 修正）：

   | `UBOOT_HANDOFF` / workflow input `handoff` | 跳过的写入 | 目的 |
   |---|---|---|
   | `full`（默认） | 无（当前基线） | 与 `u-boot.bin`（`07d2d1af…`）对照 |
   | `no-actlr` | ACTLR：`c1,c1,2` bit10\|11、`c1,c1,0` bit10 | 验证非安全定时器访问位是否影响厂商内核 |
   | `no-arch-timer` | `CNTFRQ=26MHz`（`c14,c0,0`）、`CNTP_CTL=1`（`c14,c2,1`） | 验证架构定时器写入；保留 timer mux/div |
   | `minimal` | 以上全部 + `RM_MOD_CLKSEL`/`RM_MOD_CLKDIV` | `board_early_init_f()` 不写任何寄存器，最接近原厂 loader |

   构建方式：
   - GitHub Actions → **uboot-ramboot** → Run workflow → 选择 `handoff`；产物 artifact 为
     `uz901-uboot-ramboot-<mode>`，`provenance.txt` 会记录 `handoff mode`；启动时 U-Boot 的 USB 控制台
     会打印 `handoff mode: <mode>` 以便确认当前镜像。
   - 本地：`UBOOT_HANDOFF=no-actlr OUT=out-uboot sh scripts/kernel/build-uboot.sh`（需 `arm-none-eabi-gcc`）。
   - **建议测试顺序**：`no-actlr` → `no-arch-timer` → `minimal`；每轮仍用 `uImage_dbg.bin`，观察
     `0525:a4a7` 是否出现（若 `minimal` 下 U-Boot 自身 USB/计时异常，说明 timer mux/div 不能省，
     单独回退该模式即可）。
   - 也可用最小裸机 stub 经 `bootm`/`go` 验证交接后的 CPU/内存/GIC 状态。

### 4.2 真机对照结果（2026-12-26 20:41–20:50，均用 `uImage_dbg.bin`、不写 flash）

| 轮次 | 变体 | U-Boot 大小 / sha256 前 8 位 | bootm 前关键状态 | 结果 |
|---|---|---|---|---|
| 9 | `full`（GIC-skip 基线） | 334,520 B / `07d2d1af` | `GICD_CTLR=00000000`、`SCTLR=00c5083a`、`TTBCR=0`、`VBAR` 恢复 `ffff0000`、`r2=0x20440100`、ATAG/cmdline 正常 | 跳转成功（`Starting kernel ...`）；75 s 内 `1337:0042` 仍在、无 `0525:a4a7`、无新 USB 设备、`dbg_bytes=0` |
| 10 | `no-actlr` | 334,544 B / `3cdec2ad` | 同上 | 与第 9 轮完全相同：无内核输出 |
| 11 | `no-arch-timer` | 334,544 B / `5b6edb9d` | 同上 | 与第 9 轮完全相同：无内核输出 |
| 12 | `minimal` | 334,480 B / `04acbc9f` | — | U-Boot 下载到 `0x21DF0000` 正常、COM27 已枚举，但 `打开 COM27 失败 (WinError 5)` 持续 30 s，未能 `loady`；**U-Boot 自身 USB ACM 在去掉 timer mux/div 后不稳定**，计时写入不能省 |

结论：

- GIC 安全初始化、ACTLR、`CNTFRQ`/`CNTP_CTL` 以及 `RM_MOD_CLKSEL/CLKDIV` 都不是「内核无输出」的根因；
  前三个变体在跳转前的 CPU 状态一致且正常（`GICD_CTLR=0`、`VBAR=ffff0000`、`TTBCR=0`、ATAG 正确）。
- 原厂内核对照（第 4 轮）与自编调试内核表现一致，问题仍在 U-Boot → 内核的交接约定或更底层的启动状态。
- 后续每条结果记录在 `fw/work/ramboot/auto_<variant>.log`（由本地驱动 `auto_handoff.py` 生成，
  含 `SUMMARY {...}` 行）。

## 5. 当前产物与恢复

| 文件（`fw/work/ramboot/`） | 大小 | sha256 / 说明 |
|---|---|---|
| `u-boot.bin` | 334,520 B | `07d2d1af…53899a`，GIC-skip 版（最新，commit `f2dd873`） |
| `u-boot_vbar.bin` | 334,576 B | `623513e4…95ac0`，VBAR 恢复版（未跳过 GIC） |
| `u-boot_pre_vbar.bin` | 334,504 B | commit `84a02939` 的交接待机对齐版 |
| `u-boot_ttbcr.bin` | 334,040 B | TTBCR.EAE 清除版（非根因） |
| `uImage_dbg.bin` | 4,854,756 B | `e7a8d4f3…b84d1`，USB ACM `0525:a4a7` 调试内核 |
| `uImage_boot.bin` | 5,016,868 B | 自编内核（64B uImage + 5,016,804 B Image） |
| `stock_uImage.bin` | 5,788,404 B | `8b15e909…715f1`，原厂对照内核 |
| `backup_8M.bin` | 8,388,608 B | `67402c3d…d3a0`，整片备份 |
| `u-boot_no-actlr.bin` / `_no-arch-timer.bin` / `_minimal.bin` | — | 若已从 Actions 构建，为 handoff 对照变体（以各自 `provenance.txt` 的 sha256 为准） |

恢复：任何一轮失败后拔 USB、断电重上电即回原厂系统；需要刷回时用
`python zx_rescue.py flash backup_8M.bin --part full --yes`（整片 8,388,608 B）或
`--backup-before` 先备份再操作。
