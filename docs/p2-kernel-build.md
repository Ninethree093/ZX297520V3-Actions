# Step 4：P2 自编内核构建记录（2026-12-25 已打通）

> 状态：**已编译打包 + 已在真机 RAM 引导启动成功**（2026-12-28）。
> 从公开源码树 `zx297520v3-mainline/linux-3.4` 编出 UZ901（ZX297520V3 / 8M NOR）内核，产物大小远低于 imagefs 预算；
> RAM 引导（不写 flash）已验证：调试版跑到原厂 rootfs + 用户态 + WiFi，普通版启动到原厂定制 rootfs 的 Web/RNDIS（第 8 节）。
> 写入 flash（imagefs）的冷启动已实测**失败**：原厂 U-Boot 的 `secure_verify()`（SHA256 公钥哈希 + RSA-2048 签名）拒绝未签名内核，表现为白灯无 USB；已用 failsafe 刷回原始 imagefs 恢复。路线 2（stage-1 流把 `guiEfuseStatus` 写成 1 跳过验签 + stub 调 stock loader 以 `kern` 名加载 dbg30）已打通到 `bootm`；此前冷启动仍白灯无 USB 的根因是自编 LZMA 块带 EOS 标记被 stock `lzma_decompress()` 判 `NOT_FINISHED`（原厂块由 SDK `LzmaEnc_MemEncode(writeEndMark=0)` 生成、无 EOS），另 dbg30 内核 `CONFIG_CMDLINE=""` 需要 stub 里 `setenv("bootargs", ...)` 补 `root=`。已改用 SDK `lzma.exe` 重新生成无 EOS 块（`pack_cpuap.py` 亦已改），待实机复验。故自编内核目前仍只能走 RAM 引导。经验/踩坑见 `docs/p2-kernel-debug-lessons.md` 3.6、3.9 与第 6 节。
>
> **2026-12-31 更新（路线 2 冷启动已打通）**：改用 SDK `lzma.exe` 无 EOS 块后，`bypass/`（stage-1 + 20 块）写入 imagefs 并冷启动成功：
> dbg31 首次冷启动进系统并修好 ~76s 看门狗复位（`zx_softwdt_init()` 直接 `return zx_wdt_init()`）；dbg32 修好 SSH（`CONFIG_ARM_THUMB=y`，见 `p2-kernel-debug-lessons.md` 3.10）后干净冷启动，
> SSH 连续 12/12 连接、长会话、4 路并发、8 分钟 24/24 全部通过。因此“写 flash 失败”的旧结论作废；当前设备 imagefs 即 dbg32 bypass 包。
> 注意：自编内核缺原厂闭源 `cpko`（4G/AT 不可用）与 UFI LED 驱动（`/sys/class/leds` 不存在）；日常保留 4G/AT 建议用原厂内核 + 定制 rootfs（切换方法见 `docs/flash-and-rescue.md` 第 8 节）。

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

- Image 比 stock 小约 772 KB：关闭了 ddrnet、zx234290-regulator，且 `cpko_stub.c` 里对 **49 个** modem/cpko 符号用了 `__weak` 桩（返回 0）。
  - stock 内核里能搜到 `zCatAgt`、`zOss_NvItem`、`zpsi` 等字符串，说明原厂把闭源的 `cpko`（协议栈/AT/PSM/NV 业务逻辑）**直接链接进了内核**（`drivers/cpko/cpko_main.c` 只是 `obj-m` 外壳，真正的 blob 不在公开树里）。
  - 因此本构建的 `zOss_NvItemRead/Write`、`zAti2_Send/Open`、`zUsat_*`、`zDrvLpm_*`、`zPutSkb2Psbuf`、`psm_*` 等全部走 weak 桩：**能开机 ≠ 4G 能用**。WiFi（AIC8800）、USB gadget、SPI NOR、串口/SSH/Web 这些不依赖 cpko 的部分才是有希望工作的部分。
  - 若目标是 LTE 可用，参考 OpenWrt 社区路线：主线内核 + 自己实现业务逻辑（srsUE）或把原厂 `cpko.ko` 做用户态/内核 shim（见第 7 节）。
- 回归状态（2026-12-28 RAM 引导）：开机 ✅、rootfs 挂载 ✅、nvrofs jffs2 ✅、zram swap ✅、WiFi AIC8800DC AP ✅（调试内核）、USB RNDIS 复合设备 + Web 后台 + 8080 API ✅（普通内核）；SSH 二次连接待查；4G/AT 因缺 `cpko` 不可用；ADB、`uz901 status`、看门狗、温控用户态接口待逐项回归。

## 6. 下一步（真机验证）

> 已准备好的 RAM 引导测试链路（2026-12-25，**全程不写 flash**）：
>
> 1. `scripts/kernel/build-uboot.sh` + `.github/workflows/uboot-ramboot.yml`（手动触发）
>    构建 UZ901 安全版 mainline U-Boot：`TEXT_BASE=0x21DF0000`（32MB DDR 顶部，与
>    `zx_rescue.py` 的 stage2 地址一致）、DTS memory 改为 32MB、USB ACM 控制台
>    （`stdin/stdout/stderr=usbacm` + `CONSOLE_MUX`）、`loady`（`CMD_LOADB`）、
>    ATAG 启动（`SUPPORT_PASSING_ATAGS`/`SETUP_MEMORY_TAGS`/`CMDLINE_TAG`）、
>    `machid=0x1d63`（MACH_TYPE_ZX297520V3=7523）和 stock bootargs。
>    产物：`u-boot.bin` 333,560 B（sha256 `d3600d45…d927`，`__bss_end=0x21e42aac`）。
> 2. `scripts/kernel/ramboot_test.py --uboot u-boot.bin --kernel uImage_boot.bin`
>    - 步骤 1：可选整片 8MB 备份（走已验证的 `zx_rescue.py backup full`，进 uboot_failsafe Web，不改 flash）
>    - 步骤 2：`zx_rescue.py` 的 BootROM → openloader → 把 mainline U-Boot 载到 `0x21DF0000`
>    - 步骤 3：自动识别 U-Boot USB 串口（`1337:0042` CDC-ACM，Windows 自带 usbser.sys，无需驱动/管理员），
>      发 `loady 0x21000000`，用 YMODEM 发送 `uImage`（64B 头 + Image，5,016,868 B），并校验 U-Boot 回报的 Total Size
>    - 步骤 4：`bootm 0x21000000`（uImage load/ep=`0x20448000`，ATAG 传入 machid + stock cmdline）
>    - `uImage_boot.bin` 由 `cat out-kernel/uImage out-kernel/Image > uImage_boot.bin` 生成
> 3. 恢复保证：全程不调用 `/flash_step`、不擦写 SPI NOR；内核挂死时拔 USB 断电重上电即回到原系统；
>    有整片备份时还可用 `zx_rescue.py flash backup_8M.bin --part full --yes` 整片恢复。
> 4. 观测：内核控制台是 ttyS1（1.8V UART）；无 UART 时以设备是否在 10~40 秒内重新出现网络
>    （WiFi 热点 / USB RNDIS `0525:a4aa`）判断启动成功。失败后看 `bootm` 之前 U-Boot 的输出即可定位是否加载/校验问题。
> 5. 通过后再小步替换 imagefs 里的 `cpuap_*.lzma`（先备份、保留原分块回滚）。

## 7. 芯片与社区资料

### 7.1 OpenWrt 论坛帖（2026-12-25 用户提供，非常有用）

- 帖子：<https://forum.openwrt.org/t/work-in-progress-kernel-for-zte-zx297520v3/244707>
  （*Work in Progress Kernel for ZTE zx297520v3*，2025-12-31 → 2026-12-03，13 帖）
- 关键人物与项目：
  - **Stefan Dösinger**（`stefandoesinger/zx297520-kernel`，GitLab）：把 ZX297520V3 移植到主线 6.18 → 7.4-rc2，在 D-Link DWR932-M、Tecno TR118、ZTE MF293N 上能启动到 initramfs；WiFi/以太网/NAND/SDIO 大部分可用，**LTE 尚不可用**；计划用 srsUE 重写业务逻辑，或在用户态模拟运行原厂 `cpko.ko`。
  - **Morris**：在 MF293N（64MB RAM、SPI-NAND、RTL8192E SDIO）上调试 ZSP/LTE，找到了 ZSP 启动崩溃的根因：
    - `zx297520v3.dtsi` 里 `rpmsg_m0zsp_0..3` 测试节点（base=0x82000000, size=0x20, flags=1，位于 `0x82000678..0x820006c0`）在 M0 未启动时让 ZSP 以为 M0 通道活跃而 early panic；禁用这些节点 / 启动 ZSP 前清零 `0x82000660..0x820006dc` 后，ZSP 通过 PHY 初始化并在 channel 11 发出 32 条 `0xD14C` 启动消息。
    - DPLL：`topcrm+0x18` 必须是 `0x480c2011`（491.52MHz），主线启动链给的是 `0x48348989`，需在 `zx29_zsp_start()` 释放复位前写回。
    - LPM clock 列表里 LTE/W 的 WCLK 重复（应为 PCLK）。
    - channel 40 是 ZTE ramdump 请求通道；LTE 用 channel 10–13（控制 `0xD1xx` 走 ch12、数据走 ch11，再写 doorbell bit13 `0x2000` 于 `0x01302008`），3G 约 31/32；邮箱触发寄存器 `0x01302008/0x0130200c` 是翻转位，状态看 `0x01302030/0x01302034`。
    - 原厂 `cpko.ko` 负责小区选择/SIM/鉴权/网络接口，ZSP 只做 L1/L2；`evb_cpuphy.bin` 负责 3G/4G 固件（MF293N B02 的 imagefs 里 2,410,772B）。
  - **加载/启动流程**（@jschwart、@ysfchn）：`zx297520v3-loader`（openloader 作 stage1 + mainline U-Boot 作 stage2，U-Boot 用 `arm-none-eabi-` 编译）→ `fastboot stage bootable`（zImage+DTB 或 uImage）→ `fastboot oem run:"bootz 0x21000000"`；进 USB 下载模式 `19d2:0256`，UART 1.8V；USB boot 模式等待约 5 秒后仍会从 flash 正常启动，可长期开启。
  - 恢复警告：Stefan 多次把设备卡在启动 U-Boot 阶段，需要拆 NAND 用编程器救回。
  - 相关仓库：`https://gitlab.com/stefandoesinger/zx297520-kernel/`、`https://github.com/zx297520v3-mainline/u-boot-mainline`、`https://github.com/zx297520v3-mainline/zx297520v3-loader`、`https://github.com/zx297520v3-mainline/openloader`。
- 对本项目的意义：
  - 主线路线证明**不改 flash 也能通过 USB 加载自定义内核**，可以先用这条路径验证我们编出的 vendor 3.4 内核；
  - 明确了 vendor 3.4 自编内核的边界：没有原厂 cpko blob 时 4G/AT 不可用，只能先验证启动/WiFi/USB 等；
  - 帖子未涉及 TSC、watchdog、PS buffer、PMIC 等我们已处理的点，这些仍是本项目独有的移植工作。

### 7.2 其他公开资料

- 酷安站内搜索 `ZX297520V3` 未能直接打开（`coolapk.com/search?q=...` 返回页面不存在），没有拿到酷安原帖；以下为可交叉验证的公开资料：
  - ZX297520V3（V3T）为**单核**（旧资料写 Cortex-A7；实测 `MIDR=0x410fd034` 为 Cortex-A53 r0p4，见 8.1 更正）；芯片内 AP（用户应用处理器）与 CAP/PS（协议栈处理器）分离，Linux 跑在 AP 侧，基带协议栈在 PS 侧 —— 对应源码里的 `ARCH_ZX297520V3_CAP` / `ICP_CHANNEL_PSM` / `zDrvRpMsg_*` 等。
  - 百度百科参数：28nm LTE Cat4 基带 SoC，内置 LPDDR2，支持 Linux OS，接口含 RMII/USB 2.0/UART/I2C/SDIO 3.0 等。
  - UZ901 v1.6 资料（`Mio-sha512/uz901-v1.6`）与 CSDN 相关文章提供了分区、刷机与硬件细节，与本仓库 `docs/flash-and-rescue.md`、`docs/kernel-analysis.md` 一致。

## 8. 真机调试进展（2026-12-26 ~ 12-28，dbg22 → dbg30）

> 调试手段：`DEBUG_USB_CONSOLE=1` 构建调试内核（`workflow_dispatch` 输入 `debug_console=true`，
> 产物名 `Linux-3.4.110-rt140-dbg`，gadget CDC-ACM `0525:a4a8`，`zx_bootlog` 128KB RAM 环 +
> 回放线程把每条 printk 经 USB 送出）；宿主 `ramboot_test.py --debug-log FILE` 抓日志。
> 全程只走 RAM 引导（`u-boot_state.bin` bootm 到 `0x20448000`），不写 flash。
> （dbg31/dbg32 起改走路线 2 写 imagefs 冷启动，见上「2026-12-31 更新」与 `docs/flash-and-rescue.md` 第 8 节。）

### 8.1 硬件更正

实测 `MIDR = 0x410fd034`：ZX297520V3 是 **ARM Cortex-A53 r0p4**（AArch32 only、EL3、无 EL2、
无 VFP/NEON、GICv3），不是第 7.2 节旧资料写的单核 Cortex-A7；内核仍用 `arch/arm` 32 位构建。

### 8.2 定位与修复时间线

| 版本 | 关键发现 / 修复 | 结果 |
|---|---|---|
| dbg22 | ① `arch/arm/mach-zx297520v3/spinlock.c`：RAM 引导后 hw spinlock 寄存器 bit0 恒为 1 → 绕过忙等并打印；② `mach/timex.h`：timer REFRESH ACK 轮询无界 → 加 20000 次上限；③ **clocksource 修复**：32K `ap_timer3` 在 RAM 引导后 REFRESH 不应答、计数器冻结（ktime 不走 → tick/hrtimer 停、`msleep` 不醒）→ `SOURCE_CLK_PERSISTENT=0`，改用同块 26M `ap_timer4`（3.25MHz）作 clocksource | 内核走过时间子系统 |
| dbg22b | 300s 连续抓取停在 `spi_nor_probe` 前 12284B（设备停止发包）。反汇编 `zx_pm_context_init`/`get_device_memory` 排除 5120B watermark BUG；实为 `zx_pm_init` 的 printk 走 console 路径（`console_trylock_for_printk` → `console_unlock` → `zx29_uart_console_putc` 忙等 `UART_FR_TXFF`）在 PREEMPT_RT 下死锁 | 定位 console 死锁 |
| dbg23 | `kernel/printk.c` hook 改 **ring-only**：`zx_bootlog_add()` 后直接 `printk_cpu=UINT_MAX; raw_spin_unlock(&logbuf_lock); lockdep_on(); local_irq_restore(flags); return printed_len;`，永不进 console 路径；`zx_pm_init` 各子步骤前后、`zx_pm_context_init` 首尾加 `ZXP` 标记 | 启动快到宿主打开串口前就 `panic("No init found")` → 0 字节（反向证明 console 死锁已解） |
| dbg24 | `zx_bootlog_park()`：`panic()` 与 `init_post` 的 `panic("No init found")` 改为「开 IRQ + `msleep(500)` 死循环」，让回放线程继续送环；宿主 `ramboot_test.py` 打开调试串口线程化（90s 重试）、`read` 异常不退出 | 完整启动：`zx_pm_init` 全过（17 次 alloc 共 4412B）、所有 initcall 通过、`ZXM basic_setup_done` → `VFS: Cannot open root device "mtdblock4"`（`spi-nor-dt: JEDEC ids: 5e, 50, 17` 未识别，`probe failed -2`） |
| dbg25 | `drivers/mtd/spi-nor/spi-nor.c` 32K 表补 5 个 stock 实测支持的 8MB NOR：`P25Q64SL 0x856017`、`BY25FQ64EL 0x686017`、`HS25LQ64A 0x5e5017`、`XM25LU64C 0x164117`、`SK25LP128 0x257018`（均 `32K×256, QUAD_READ`） | `HS25LQ64A (8192 Kbytes)` → 6 个 cmdlinepart 分区 → `VFS: Mounted root (squashfs) on 31:4` → 原厂 `/sbin/init`、`nvserver` 起来（**首次在自编内核上跑原厂 rootfs**）。新问题：① jffs2 `compression type 0x08 not available` 刷屏；② `nvserver` 在 `read_only_partitons_table_init` 的 `strcmp` 崩（`read_only_partition_name` 被 autostub 成函数） |
| dbg26 | fragment 加 `CONFIG_JFFS2_COMPRESSION_OPTIONS=y`、`CONFIG_JFFS2_LZMA=y`、`CONFIG_PARTS_GUARD=y`（nvrofs mtd1 是 LZMA jffs2；`partition_guard.c` 必须编进来）；宿主 `usb_present()` 加 pyserial `list_ports` 兜底 | jffs2 报错消失、zram swap 12284k 正常；新 oops：`rc`(pid 633) 写 `/proc/sys/kernel/sysentry` → `proc_sysentry_dointvec_minmax` → `up(&sem_SysEntry)` 空指针（`__up.isra.0+0xc`，`r0=0`），因为 `kernel/sysctl.c` 里 `sem_SysEntry` 从未初始化 |
| dbg27 | `kernel/sysctl.c`：`struct semaphore sem_SysEntry = __SEMAPHORE_INITIALIZER(sem_SysEntry, 0);`；workflow 产物 path 加 `out-kernel/System.map`（以后不再靠 dbg22 map 偏移推算符号） | **oops/panic 全消失**，138MB 抓取、环 35714B 稳定不再增长：`rc` 写 sysentry 成功，用户态脚本一路跑（zram swap 12284k、`g_read_only_partition_table` 打印 offset 0x0/0x40000、`@@@initWlan@@@`、`rwnx_mod_init` rwnx v6.4.3.0、`parse_nofast_port` iptables 规则、`cplog open`）。遗留问题：**WiFi SDIO 卡枚举不出来** —— `mmc0: host doesn't support card's voltages` / `error -22 whilst initialising SDIO card`，`mmc1` 空槽同样表现（该驱动对无卡就是 resp[0] 电压位为 0）；最后 rwnx 报 `register_driver timeout or error` |
| dbg28 | 对比 stock 内核字符串：stock 含 `aic_mifi_en`/`aic_mifi_power_en`、不含 `aic_ufi_*` → stock 是 `CONFIG_AIC8800_MIFI_EN=y`（WiFi 芯片 EN=GPIO85、POWER_EN=GPIO130），而 fragment 里该选项未开，走的是 GPIO123/129 分支 → 芯片没上电。fragment 改为 `CONFIG_AIC8800_MIFI_EN=y` | **WiFi 全通**：`mmc0: new SDIO card at address 2cd7`（vendor 0xc8a1 / device 0xc08d，AIC8800DC，SDIO 100MHz）→ rwnx 加载 `fmacfw_patch/calib_8800dc_h_u02.bin` → `wlan0`/`wlan0-vxd` 创建 → `wlan0: AP started` + WPA key → `br0: port 1(wlan0) forwarding` → 国家码 CN；周期 `get_chip_temp degree=33..36`，环稳定无 oops |
| dbg29 | 普通（非调试）内核 `DEBUG_USB_CONSOLE=0` + dbg28 全部修复，RAM 引导验证 stock USB gadget（android.c，0525:a4aa）能否起来 | **失败**：bootm 后 60s+240s USB 拓扑完全不变（`1337:0042` 一直在、`seen_a4aa: false`），内核连 USB 控制器都没初始化。根因：① build-kernel.sh 把 RAM 引导必需补丁（hwlock bypass、timer ACK 限时、clocksource→ap_timer4、spi-nor 8MB id）放在 `DEBUG_USB_CONSOLE=1` 块内，普通构建没带上；② 普通内核 printk 走 console 路径，`zx29_uart_console_putc()` 对 `UART_FR_TXFF` 无界忙等，卡在 `zx_pm_context_init` 的 `pr_info` |
| dbg30 | build-kernel.sh：6/7g 两块补丁移出 DEBUG 块无条件生效；新增 2c 块：`kernel/printk.c` `console_trylock_for_printk` 的 `lock=0`（printk 不再调 console 驱动），`zx29_uart_console_putc` TXFF 等待加 200000 次上限。commit `a2144633`（run `52096496363`，push 触发即 `debug_console=false`） | **普通内核首次真机启动成功**：`Image` 5,049,748B（sha256 `3aaba610…`）、`uImage_20448000.bin` 5,049,812B（sha256 `8a6601d5788a261f`）。`bootm` 后 1s `1337:0042` 断开（内核接管 USB）→ 8s `19d2:0548` → 11s `19d2:0581`（当前 flash 里定制 rootfs 配置的 ZTE 复合设备：RNDIS + AT/LOG 串口）稳定存在；主机拿到 `192.168.100.100/24` 网关 `192.168.100.1`，`http://192.168.100.1/index.html` 200（46KB，UZ901 管理后台），`8080 /api/state` 200（需登录；登录后 `sys` 正常：uptime 475→751s、mem 12.5M/23M、root 2.8M）。`uname -a` = `3.4.110-rt140 #2 PREEMPT RT Sun Dec 27 10:46:02 UTC 2026`（即 dbg30 构建）。遗留：SSH(22) 在连过一次后关闭，待查 |
| dbg31 | 修复 ~76s 看门狗复位：`drivers/watchdog/zx_soft_wdt.c` 的 `zx_softwdt_init()` 改为直接 `return zx_wdt_init()`，`g_wdt_nv` 非法时回落 `WDT_OFF`（commit `eb40ee3`，run `52659287258`） | 路线 2 冷启动**首次进系统**：`[zx_wdt_thread]` 运行、连续在线 >20 分钟不再复位；WiFi/Web/8080/SSH 正常。遗留：SSH 22 端口连一次后 dropbear 监听进程崩溃（`rc=139`），随后端口 LISTEN 但超时 |
| dbg32 | `uz901_8m.fragment` 加 `CONFIG_ARM_THUMB=y`：stock rootfs 的 uClibc 0.9.33.2 含 Thumb-2 代码，而 `CONFIG_ARM_THUMB=n` 时 `arch/arm/kernel/signal.c: setup_return()` 不清 PSR_T_BIT，dropbear 的 ARM 信号处理器以 Thumb 状态执行垃圾指令 → SIGSEGV/SIGILL（根因见 `p2-kernel-debug-lessons.md` 3.10）。commit `d9db7f3`，run `52888434396`，Image sha256 `08bcc023...` | 干净冷启动（无测试残留）：SSH 12/12 连接、20s 长会话、4 路并发、8 分钟 24/24 全通过，监听 PID 恒定、无 core；`zx_wdt_thread` 在。遗留：`/sys/class/leds` 缺失（UFI LED 驱动 `CONFIG_LEDS_ZX297520UFI` 源文件不在公开树、Makefile 被注释） |

### 8.3 普通内核（debug_console=false）的 RAM 引导要点

1. **RAM 引导补丁对两种构建都必须生效**：`build-kernel.sh` 的 `# 6)`（spinlock.c hwlock 忙等旁路、timex.h timer REFRESH ACK 20000 次上限、`SOURCE_CLK_PERSISTENT 0` 切 26M `ap_timer4` clocksource）与 `# 7g)`（spi-nor 补 5 个 8MB NOR id）已移到 `# 3b.` 之前，不再放在 `DEBUG_USB_CONSOLE=1` 块里。验证：Image 里可搜到 `zxfix: hwlock`、`zxfix: timer refresh`、`ap_timer4` 字符串。
2. **printk 不能阻塞在 ttyS1 console 上**：新增 `# 2c)` 块
   - `kernel/printk.c` 的 `console_trylock_for_printk()` 中 `int lock = !early_boot_irqs_disabled && ...` 改为 `int lock = 0;` → printk 只进 log buffer，永不调用 console 驱动（`dmesg` 仍可看）；`zx29_uart_console_putc()` 的 `UART_FR_TXFF` 忙等加 `zx_spin > 200000` 上限作为兜底。
   - 副作用：普通内核对 1.8V 物理串口（ttyS1）没有 console 输出；用户态写 `/dev/ttyS1` 走 uart_start 不受影响。
   - 锚点在本地源码树核对：printk.c 唯一 1 处、zx29_uart.c 唯一 1 处、spinlock.c 1 处、timex.h 3 处、`SOURCE_CLK_PERSISTENT` 1 处。注意 build.log 只含 make 输出，补丁命中与否需靠 Image 字符串或构建 step 日志确认。
3. **真机观察方法**（`fw/work/ramboot/trace_dbg30.py`）：RAM 引导后 `bootm` 输出 "Starting kernel..."，之后靠宿主 USB 拓扑变化判断：原厂 U-Boot gadget `1337:0042` 消失 = 内核接管 USB；随后出现的 gadget 取决于 flash 里 rootfs 的配置（本机为 `19d2:0581` RNDIS 复合设备，主机网卡 `192.168.100.100/24`）。

### 8.4 经验与踩坑总结

见 [`docs/p2-kernel-debug-lessons.md`](p2-kernel-debug-lessons.md)：无 UART 调试通道（RAM 环 + CDC-ACM `0525:a4a8` + 整环重放 + `ZXD1` 状态行）、时钟/printk/panic/配置/调试 gadget 各类坑与根因、定位卡点的标准流程、验证方法与写入 imagefs 的风险提示。
