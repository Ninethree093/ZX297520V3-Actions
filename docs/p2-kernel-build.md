# Step 4：P2 自编内核构建记录（2026-12-25 已打通）

> 状态：**GitHub Actions 的 kernel job 已成功**，从公开源码树 `zx297520v3-mainline/linux-3.4`
> 编出 UZ901（ZX297520V3 / 8M NOR）可打包的内核，产物大小远低于 imagefs 预算。
> **尚未在真机上启动验证**（见第 6 节）。

## 1. 构建入口

- 工作流：`.github/workflows/build.yml` 的 `kernel` job → `bash scripts/kernel/build-kernel.sh`
  - 环境：`ubuntu-latest`，`OUT=$GITHUB_WORKSPACE/out-kernel`
  - 无论成功失败都会上传 artifact `uz901-kernel`（`Image`、`uImage`、`cpuap_*.lzma`、`config`、`build.log`、`merge.log`、`package.txt`、`provenance.txt`）
- 脚本：`scripts/kernel/build-kernel.sh`
  1. 下载 gcc 4.9.2 `arm-linux-gnueabi-`（old-releases.ubuntu.com 的 deb 解包到 `/`，与 `-rt140` 内核同代）
  2. 下载 `zx297520v3-mainline/linux-3.4` master 源码（`SRC_URL`）
  3. 应用 `scripts/kernel/include/` 下缺失头文件（含 `mach/*.h`、`NvParam_drv.h`、`pub_debug_info.h`、`zpsi_api.h`、`drvs_lpm.h` 等）、`cpko_stub.c`（weak stub）与 Kconfig 追加项，并对几处 v2/v3 不兼容代码打补丁（见第 3 节）
  4. `make zx297510ufi_defconfig` → `merge_config.sh uz901_8m.fragment` → `oldconfig`
  5. `make ARCH=arm CROSS_COMPILE=arm-linux-gnueabi- Image`，最多 8 轮：每轮失败由 `autostub.py` 把 `undefined reference` 的 modem/cpko 符号追加成 `cpko_stub.c` 里的 `__weak` 桩
  6. `pack_cpuap.py`：384B 填充头 + 64B uImage 头（重算 hcrc/dcrc，`load=ep=0x20448000`）+ Image → 按 262,144B 切片，每片独立 LZMA_ALONE（dict 512KiB、lc3 lp0 pb2、回填 8 字节未压缩长度）→ `cpuap_00.lzma …`

## 2. 配置策略（`scripts/kernel/uz901_8m.fragment`）

以 `zx297510ufi_defconfig` 为底，按 `docs/kernel-analysis.md` 的实测清单覆盖：

- 平台：`CONFIG_ARCH_ZX297520V3=y`、`CONFIG_ARCH_ZX297520V3_UFI=y`、`CONFIG_MIN_8M_VERSION=y`
- 与 stock 对齐：`PREEMPT_RT_FULL=y`、`SWAP=y`、`ZRAM=y`、无 `MODULES` / `IKCONFIG` / `KALLSYMS`
- 外设：`NET_ZX29_AT=y`、`PS_NET=y`、`CPNV=y`、`ZX29_WATCHDOG=y`、`TSC_ZX29=y`、`MMC_DW_IDMAC=y`、`USB` + `DWC_OTG_USB` + `USB_GADGET` 等
- 显式关闭（v2 专用或与 v3 头不匹配）：`7510_DDR_AP_NET`、`REGULATOR_ZX234290`、`DDR_ZX29`、`RPM_ZX29`、`MMC_ZX29_EDMAC`

## 3. 移植修复清单（按提交顺序）

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | `drivers/net/ddr/ddrnet.c`：`PS_ID`、`PSBUFFER_MEM_BASE/SIZE` 未定义 | ddrnet 是 ZX297510 AP↔PS 网卡；v3 `icp.h` 无 `PS_ID`，v3 `memory.h` 无 PS buffer；stock `kernel.bin` 里没有任何 ddrnet 字符串 | fragment `# CONFIG_7510_DDR_AP_NET is not set` |
| 2 | `psnet_io.c` / `at_io.c`：`zAti2_Send`/`zAti2_Open` 等 implicit declaration | 非 `CONFIG_CPPS_KO` 构建下 `CPPS_FUNC(cb, f)` 展开为裸 `f`，这些 cpko 函数只在 `module.h` 的 `struct cpps_callbacks` 里，树中无原型 | `scripts/kernel/include/zpsi_api.h` 补 7 个原型（`zAti2_Send/Open`、`zGetUpLinkSduSize`、`zAti2_RegRecvCb`、`zUsat_RegisterSendMsgFun`、`zUsat_SendAtCmd`、`zAt_AutoTestInit`） |
| 3 | `zx234290-regulator.c`：`BUCK0_VOL` 等寄存器宏未定义、`struct zx234290_board` 无 `regulator_pdata` | 驱动按更新版 PMIC 头写的，v3 板级文件都没有 `regulator_pdata`，且树内无 regulator 消费者 | fragment `# CONFIG_REGULATOR_ZX234290 is not set`（保留 `CONFIG_REGULATOR=y`） |
| 4 | `zx-pm.c`：`zx_idle_get_idle_flag` / `psm_record_time_cnt` / `psm_record_time` 未声明 | `psm_record_time*` 定义在 `#ifdef CONFIG_ZX_RAM_CONSOLE` 内但 `pm_psm_flag_print()` 无条件使用；`zx-cpuidle.h` 的 extern 只在 recovery/TestHarness 分支 | `build-kernel.sh` 内嵌 python：把定义移出 guard；在 `zx-cpuidle.h` 补 `extern int zx_idle_get_idle_flag(void);` |
| 5 | `zx-cpuidle.c`：`zDrvLpm_IrqDisable/Enable` implicit | 同上，cpko 回调无原型 | `include/drvs_lpm.h` 在 `LPM_RAT_E` 后补原型 |
| 6 | `at_io.c:569`：`zAt_AutoTestInit` implicit | 同上 | `zpsi_api.h` 追加 `unsigned int zAt_AutoTestInit(void);` |
| 7 | `tsc/zx-tsc.c`：`IRAM_BASE_ADDR_PUB_RF/SLAVE_AFC/TPC` 未定义 | v2 的 IRAM 宏；v3 TSC 块在 `IRAM_TSC_BASE`（`ZX_IRAM0_BASE+0x4800`），`zx-tsc.h` 用 `TSCTRL_TEMPADC1(+0x100)`、`TSCTRL_TEMPADCRF(+0x108)`、`TSCTRL_TEMPADCRFd(+0x10c)` | `build-kernel.sh` 给 v3 `mach/iomap.h` 追加别名：`TPC=IRAM_TSC_BASE`、`SLAVE_AFC=IRAM_TSC_BASE+0x100`、`PUB_RF=IRAM_TSC_BASE+0xc0` |
| 8 | `watchdog/zx_soft_wdt.c`：`IRAM1_BASE_ADDR` 未定义；`usb/core/hcd.c`：`PSBUFFER_MEM_SIZE` 未定义；`usb/core/hub.c`：`hub_release` 未声明 | v2 的 `IRAM1_BASE_ADDR+0x2800` 0x800 块即 v3 `IRAM_BASE_ADDR_LINUX_STATISTIC`；v3 无 PS 零拷贝窗口（`vir_addr_ddrnet=0`）；厂商树丢了 `hub_release` 前置声明 | `build-kernel.sh`：`memory.h` 追加 `IRAM1_BASE_ADDR = ZX_IRAM0_BASE+0x2400`、`PSBUFFER_MEM_BASE/SIZE = 0`；`hub.c` 在 `hub_is_superspeed()` 前补 `static void hub_release(struct kref *kref);` |

## 4. 构建结果（commit `3ddd1bde`，run `51728185529`）

| 项目 | 数值 |
|---|---|
| Image | 5,016,804 B（stock 5,788,340 B） |
| Image sha256 | `67283e33a193039625ec4603897222f2306351ae069d61efa96bdbb3ee0286b8` |
| 打包流 | 384 + 64 + 5,016,804 = 5,017,252 B |
| uImage 头 | `magic 27051956`、`load=ep=0x20448000`、name `Linux-3.4.110-rt140`，hcrc/dcrc 校验通过 |
| 分块 | 20 块（前 19 块 262,144B，末块 36,516B） |
| LZMA 总计 | **1,892,067 B**（stock 2,991,239 B；预算 3,056,775 B） |
| 差值 | **-1,099,172 B**（约剩 1.1 MB 余量，`fits budget: yes`） |
| 解压校验 | 20 块逐一解压长度与头内长度一致，拼接后与 384+64+Image 完全一致 |
| 工具链 | `arm-linux-gnueabi-gcc 4.9.2`（Ubuntu/Linaro 4.9.2-10ubuntu10） |

## 5. 与 stock 的差异（待真机回归项）

- Image 比 stock 小约 772 KB：关闭了 ddrnet、zx234290-regulator，且 `autostub` 对少量未解析的 modem/cpko 符号用了 weak 桩（返回 0）。
- 这些 weak 桩在真机上可能导致对应功能（如部分 RPM/AT 回调、LPM 开关）行为与 stock 不同，需要逐项验证：开机、WiFi（AIC8800/hostapd）、4G（PPP/AT/RNDIS）、USB ADB、SSH/Web、`uz901 status`、zram swap、看门狗、温控（`/sys/zx_tsc`）。

## 6. 下一步（真机验证）

1. 整片 8MB 备份 + 单独备份 mtd3（imagefs）已有方案（`zx_rescue.py backup`）。
2. 先用 RAM 方式验证：由 U-Boot（`uboot_failsafe` 或 openloader 后的 U-Boot 命令行）把 `Image`/`uImage` 载到 `0x20448000` 并 `bootm`，不动 flash；确认能进内核、挂载 rootfs、起 WiFi/4G。
3. 通过后再小步替换 imagefs 里的 `cpuap_*.lzma`（先备份、保留原分块回滚）。

## 7. 芯片与社区资料（2026-12-25 检索）

- 酷安站内搜索 `ZX297520V3` 未能直接打开（`coolapk.com/search?q=...` 返回页面不存在），没有拿到酷安原帖；以下为可交叉验证的公开资料：
  - ZX297520V3（V3T）为**单核** Cortex-A7，V3V 才是双核；芯片内 AP（用户应用处理器）与 CAP/PS（协议栈处理器）分离，Linux 跑在 AP 侧，基带协议栈在 PS 侧 —— 对应源码里的 `ARCH_ZX297520V3_CAP` / `ICP_CHANNEL_PSM` / `zDrvRpMsg_*` 等。
  - 百度百科参数：28nm LTE Cat4 基带 SoC，内置 LPDDR2，支持 Linux OS，接口含 RMII/USB 2.0/UART/I2C/SDIO 3.0 等。
  - UZ901 v1.6 资料（`Mio-sha512/uz901-v1.6`）与 CSDN 相关文章提供了分区、刷机与硬件细节，与本仓库 `docs/flash-and-rescue.md`、`docs/kernel-analysis.md` 一致。
