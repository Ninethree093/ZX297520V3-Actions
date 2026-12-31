# Step 4 附：自编内核真机调试经验、成果与踩坑总结（2026-12-27 ~ 12-28）

> 对应时间线：dbg22 → dbg30（`docs/p2-kernel-build.md` 第 8 节是逐版记录，本文按「主题」归纳可复用的经验和坑）。
> 调试通道：`DEBUG_USB_CONSOLE=1` 构建的内核（`build.yml` 的 `debug_console=true`），
> 用 128KB RAM 环 + CDC-ACM（`0525:a4a8`）把 printk 从 USB 送出来，全程无 TTL/UART。
> 所有实验都走 RAM 引导（`scripts/kernel/ramboot_test.py`，mainline U-Boot `0x21DF0000` → `bootm 0x20448000`），
> **不写 flash**，设备断电重上电即回原系统。

---

## 1. 当前成果（截至 2026-12-28）

| 项目 | 状态 | 证据 |
|---|---|---|
| 自编 3.4.110-rt140 内核在真机启动 | ✅ | dbg24 首次走完所有 initcall；dbg25 挂到原厂 squashfs rootfs；dbg28 用户态全通 |
| SPI NOR 8MB 识别 / 6 分区 / rootfs 挂载 | ✅ | `spi-nor-dt: HS25LQ64A (8192 Kbytes)`、`6 cmdlinepart partitions found`、`VFS: Mounted root (squashfs) on 31:4` |
| nvrofs（jffs2 LZMA）、zram swap | ✅ | `CONFIG_JFFS2_LZMA=y`、`zram swap 12284k` |
| WiFi（AIC8800DC/SDIO） | ✅（调试内核） | `mmc0: new SDIO card`、`wlan0: AP started`、`br0: port 1(wlan0) forwarding`、`get_chip_temp degree=33..36` |
| 普通（非调试）内核 RAM 启动 | ✅ | dbg30：bootm 后 1s 接管 USB，11s 出现 `19d2:0581`（原厂定制 rootfs 的 RNDIS+AT/LOG 复合设备） |
| 用户态系统稳定 | ✅ | `http://192.168.100.1/index.html` 200、`:8080/api/state` 200（登录后 `sys` 正常），`uname -a` = 自编内核 |
| 内核写入 flash（`/mnt/imagefs/cpuap_*.lzma`） | ❌ 已实测失败（secure_verify） | 20 块写入并校验通过，冷启动白灯无 USB；原厂 U-Boot 对 AP 镜像做 SHA256(pubkey)+RSA-2048 签名校验，自编内核首 384B 为 0 填充 → 校验失败不 `bootm`。已回滚恢复（见 3.7） |
| 4G/AT/语音 | ❌ 预期不可用 | 闭源 `cpko` 业务逻辑不在公开源码树，相关符号走 weak 桩（返回 0） |
| SSH 二次连接 | ⚠️ 待查 | 首次连接成功，之后 port 22 refused；Web/8080/53 正常 |

## 2. 调试通道（为什么没有 UART 也能看到启动日志）

无 TTL 情况下，最终稳定方案是「内核内 RAM 环 + USB CDC-ACM 回放」：

1. `kernel/printk.c` 的 `vprintk` 每格式化一行就 `zx_bootlog_add()` 写入 128KB 环（`zx_bootlog_ring`，记录 `head/tail/sent`）。
2. `drivers/usb/gadget/zx_dbg_acm.c` 注册一个最简 CDC-ACM gadget（**PID `0x0525:0xa4a8`**），复用 `g_android.o` 里的 composite/u_serial/f_acm 代码（因为 vendor Makefile 把 android.c 整包编成一个 obj，不能再链接 stock `g_serial`）。
3. `subsys_initcall` 启动 `zxbootlog` 线程，等主机连接后（`wait_for_completion(&zx_bl_conn)`）不断把环里 `sent..head` 的字节经 `zx_gs_console_write()` 写入 gs_buf（绕过 ttyGS0 的 `open_count` 检查，直接用了 gs_buf + `gs_start_tx`）。
4. 当 `sent` 追平 `head` 时写一条状态标记并**从环头重放**：
   `ZXD1 p=编号 it=迭代 head=尾 head 值 tail= sent= ws/wa/da/sp/oc/wpe/pu/su`。
   - 早期枚举/应用尚未打开串口时写出的字节会被丢掉，所以「重放整环」是拿全日志的关键。
   - 宿主 `ramboot_test.py --debug-log FILE` 读到的就是这一股流；用 `ZXD1` 里最大 `head` 的那一遍完整环即可还原最终状态（`scripts/kernel/extract_ring.py <usklog.bin> <out.txt>` 即按此抽取 head 最大且 tail==0 的完整环）。
   - 判定内核是否还活着：多次重放里 `head` 是否继续增大；若 `head` 不再变化且流断了，说明内核 panic/挂死（USB gadget 也随之冻住）。

常用调试内核配置：`DEBUG_USB_CONSOLE=1` 会把 `uz901_8m_debug.fragment` 合并进来（g_serial/CDC-ACM、关闭抢占等），并把 uImage 名改成 `Linux-3.4.110-rt140-dbg`。

## 3. 踩坑与根因（按主题）

### 3.1 时钟 / 同步子系统：RAM 引导后「时间不走」的连锁反应

| 现象 | 根因 | 修法 |
|---|---|---|
| 内核很早卡在 `_hw_spin_lock` 自旋，永不返回 | 硬件锁 `hwlock_regs[hwid]&1` 读回恒为 busy（RAM 引导未走原厂初始化，或 realm 状态残留） | `arch/arm/mach-zx297520v3/spinlock.c` 旁路忙等并 `pr_warn`，打印一次 `zxfix: hwlockN busy val=... bypassed` |
| 某次 timer refresh 后不再前进 | `include/mach/timex.h` 的 REFRESH ACK 轮询没有超时 | 加 20000 次上限并打印 `zxfix: timer refresh ACK timeout base=...` |
| `zx29_kpd_init` 卡在 `msleep(1)`；`mdelay` 却正常 | clocksource 用的 32K `ap_timer3`（`base=0xf8446000`）在 RAM boot 下 REFRESH ACK 超时/不计数 → ktime/jiffies/hrtimer 冻结 → `msleep` 永远不醒 | `SOURCE_CLK_PERSISTENT` 从 `1` 改 `0`，clocksource 切到同块 26M/8 = 3.25MHz 的 `zx29_ap_timer4`（日志 `Switching to clocksource zx29_ap_timer4`） |
| 调试线程用 `msleep` 时无声卡死 | 同上，在时钟修好之前 `msleep` 不可用 | 调试路径统一 `mdelay(1)+yield()`；`mdelay` 用忙等，不依赖 tick |

> 经验：拿到一个「能跑到某个 initcall 就停」的现象时，先查 clocksource 是否在计数（`sched_clock`/`clocksource` 切换打印、timer refresh 打印），再怀疑具体驱动。`msleep` 不醒而 `mdelay` 正常 = 时钟源/tick 问题。

### 3.2 printk / console：无 UART 时的隐形死锁

- **无界忙等**：`drivers/tty/serial/zx29_uart.c` 的 `zx29_uart_console_putc()` 在 `UART_FR_TXFF`（TX FIFO full）上死等。RAM 引导时 ttyS1 的时钟/TX 状态可能异常，TXFF 一直为 1 → 任何在 initcall 里的 `printk` 卡死（dbg22 的「最后一行 `alloc size: 96`」就是挂在**下一行 printk 的 console 路径**，不是内存分配）。修法：忙等加 `zx_spin > 200000` 上限。
- **PREEMPT_RT 下的 console 锁**：`console_trylock_for_printk`/`console_unlock` 路径在多处会阻塞；调试版（`DEBUG_USB_CONSOLE=1`）直接把 printk 钩子做成 **ring-only**：`zx_bootlog_add()` 后解锁并 `return`，完全不进 console。普通版则把 `console_trylock_for_printk()` 里的 `int lock = ...` 改成 `int lock = 0`（printk 只入 log buffer，不调用 console 驱动），副作用：普通内核对物理 ttyS1 不再有 console 输出（用户态自己 `write` `/dev/ttyS1` 不受影响）。
- **`autostub` 的弱符号坑（两个）**：
  1. `read_only_partition_name` 本应是**数组数据**，因为 `CONFIG_PARTS_GUARD` 没开、`partition_guard.c` 没编，`autostub.py` 生成的是 `__weak int read_only_partition_name(void){return 0;}`——函数！`strcmp(part->name, read_only_partition_name[i])` 读到的是代码字节 → 数据访问异常（`Unable to handle kernel paging request`，PC=`strcmp`）。修法：`uz901_8m.fragment` 打开 `CONFIG_PARTS_GUARD=y`，并在 `System.map` 里核对符号变成 `D` 段（数据）。
  2. `sem_SysEntry` 未初始化：`rc` 写 `/proc/sys/kernel/sysentry` 时 `up(&sem_SysEntry)` 的 `r0=0` → oops。修法：`kernel/sysctl.c` 里加 `struct semaphore sem_SysEntry = __SEMAPHORE_INITIALIZER(sem_SysEntry, 0);`。核验：`System.map` 中符号在已初始化数据段。

### 3.3 panic / oops 会直接杀掉你的 USB 调试通道

- dbg23 把 printk 做成 ring-only 后启动飞快，但内核在宿主打开调试串口前就走到 `init_post` 的 `panic("No init found")`（RAM boot 没 rootfs）；panic 会关中断/停调度 → UDC 控制请求无人应答 → 宿主 `SetCommState` 阻塞几分钟、收到 **0 字节**。
- dbg24 引入 `zx_bootlog_park()`：把 `init_post` 的 `panic("No init found...")` 与 `kernel/panic.c` 的 `panic()`（`bust_spinlocks(0)` 之后）替换为「开 IRQ + `msleep(500)` 死循环」。内核不再死、调度继续、回放线程仍能把环送出来。dbg24 因此第一次拿到完整启动日志（132MB 抓取，环 head 33559）。
- **经验**：任何会导致 panic 的路径（无 rootfs、缺驱动、oops）都会让 USB 调试通道瞬间消失，表现为「宿主打开串口超时」而不是「日志里有 panic」。要么先 park，要么保证 rootfs/init 存在。
- 涉及 `init/main.c` 的 `init_post` 与 `kernel/panic.c` 的补丁都属于调试构建；普通内核不要 park。

### 3.4 内核配置/数据缺失（会让启动半路失败）

| 现象 | 根因 | 修法 |
|---|---|---|
| `VFS: Cannot open root device "mtdblock4"`，`spi-nor-dt: JEDEC ids: 5e, 50, 17` 不识别 | 公开树的 `spi-nor.c` 32K 表只有 16MB 型号；原厂 stock 内核多 5 个 8MB 型号（从 stock uImage 的 `flash_info` 表反解）：`P25Q64SL 0x856017`、`BY25FQ64EL 0x686017`、`HS25LQ64A 0x5e5017`（本机）、`XM25LU64C 0x164117`、`SK25LP128 0x257018`，均 32K×256 sector、page 256、QUAD_READ | `build-kernel.sh` 的 `# 7g)` 在 32K 表插入这 5 项（现在无条件生效，普通构建也带） |
| `jffs2: compression type 0x08 not available` 刷屏 | nvrofs(mtd1) 是 LZMA 压缩的 jffs2，fragment 没开 `JFFS2_LZMA`/`JFFS2_COMPRESSION_OPTIONS` | `uz901_8m.fragment` 打开两项 |
| WiFi SDIO 卡完全枚举不到（`host doesn't support card's voltages` / mmc0/mmc1 报 -22） | 我们的 fragment 未开 `CONFIG_AIC8800_MIFI_EN`，走 `#else` 分支给 WiFi 上电的 GPIO 是 123/129（ufi 板），而本机是 miFi 板的 GPIO 85（chip EN）/130（power EN）；stock 内核字符串里只有 `aic_mifi_en`/`aic_mifi_power_en` | `uz901_8m.fragment` 加 `CONFIG_AIC8800_MIFI_EN=y`（dbg28，WiFi 全通：SDIO 卡识别、固件加载、wlan0 AP、br0 转发、温控轮询） |

### 3.5 调试 gadget 本身的坑（0525:a4a8）

- **PID 冲突**：最初用 `0x0525:a4a7`，Windows 的 ZTE NMEA 驱动（`oem74.inf`）会抢绑并报 Code 10（设备无法启动）→ 改 `0x0525:a4a8`，`usbser.sys` 正常绑定成 COM 口。
- **收不到字节**：ttyGS0 从未被用户态打开，`gs_open_count` 为 0，early console write 被 `open_count` 检查挡掉；且 `port_usb` 在枚举完成前为 NULL。修法：绕过 `open_count`，惰性分配 `gs_buf`/`gs_alloc_requests`，在 `gserial_connect()`（`port->port_usb = gser` 之后）用 `complete(&zx_bl_conn)` 唤醒线程。
- **线程卡住/空转**：
  - 用 `msleep` 会因时钟源问题永久睡死（见 3.1），后改 `wait_for_completion` + `mdelay(1)+yield()`；
  - 若线程空转不 `yield` 会饿死 `kernel_init` 导致枚举失败（st2）；
  - 不要在枚举/复位期发数据，宿主侧应以「出现 `0525:a4a8` 且 `SetCommState` 成功」为准；
  - 宿主 `usb_present()` 只靠 PowerShell 查询时偶发返回空集，`ramboot_test.py` 已加 pyserial `list_ports` 兜底。
- **输出量很大**：一次启动日志 27~77KB，`--debug-log-seconds` 要给够（60s 常见只抓到前 12KB 就因内核 panic 截断；dbg24 起 pad 后 200s 抓 132MB 重放流）。真实还原看 `ZXD1 head` 最大值。

### 3.6 把自编内核写进 imagefs：stock U-Boot 的 secure_verify（2026-12-28 实测）

- 用 SSH 在 stock 系统上把 dbg30 的 20 块 `cpuap_00..19.lzma` 写入 `/mnt/imagefs`（先删旧 23 块腾空间，再上传，回读 20/20 一致、imagefs 占用 72%），冷启动（不短接）后表现为：**白灯常亮、电脑完全看不到 USB 设备、无网络**。
- 根因在 stock U-Boot（`fw/work/uboot_src`）：`drivers/misc/load.c` 的 `fs_load_arm_image_linux()` 解压 `cpuap_*.lzma` 后调用 `secure_verify()`：
  - 只有当 `guiEfuseStatus == 0`（efuse 的 `secure_flag==0xFF` 且 `puk_hash` 有效，即出厂安全启动开启）才校验；
  - NOR 分支（`g_nor_flag == 1`）在 `drivers/efuse/efuse.c`：取镜像开头 `sImageNewHeader` 的 380 字节公钥区做 SHA256 与 efuse `puk_hash` 比对（失败 `PubKey Hash Verify -> Failed !`，返回 1），再对该公钥做 RSA-2048 运算比对 `uiHashY` 与实际镜像的 SHA256（失败 `LegacyImg Verify -> Failed !`，返回 3）；
  - 原厂 `cpuap` 流开头是签过名的 `sImageNewHeader`（384 字节区）；我们打包时该处是全 0 填充（`pack_cpuap.py --hdr cpuap_hdr_384.bin`），必然过不了校验 → `fs_load_arm_image_linux` 返回 1，U-Boot 不执行 `bootm`，无任何 USB/串口输出（只有电源白灯）。
- **结论**：不改原厂 U-Boot / 不写入 efuse 的前提下，自编未签名内核**不能**通过 stock U-Boot 的 flash 启动路径；RAM 引导（mainline U-Boot + `bootm`）不受此限制。若要 flash 启动自编内核，需要替换 `uboot` 分区（去掉 `secure_verify` 或换成自己的 U-Boot），风险与工作量都更高（先确认 `uboot` 分区可由 failsafe 写入并可用整片备份恢复）。
  - 2026-12-29 补充：用 `guiEfuseStatus=1` 的 stage-1 流绕过 `secure_verify` 的路线 2 已打通到 `bootm`（见 3.9）；此前冷启动白灯无 USB 的根因不是验签，而是自编 LZMA 块带了 EOS 标记被 stock `lzma_decompress()` 拒绝（原厂块无 EOS）；已改用 SDK `lzma.exe` 生成无 EOS 块（并保留 stub 里补 `root=` 的 `setenv`，因为 dbg30 内核 `CONFIG_CMDLINE=""`），待实机复验。
- **回滚流程（已实测）**：短接 BOOT+1.8V → DL1 → `zx_rescue.py ramboot` 载入 Web Failsafe（`192.168.72.1`）→ `zx_rescue.py flash imagefs_backup_orig.bin --part imagefs --no-ramboot --yes`（从整片 `backup_8M.bin` 切出的 `[0x68000, 0x488000)` 4,325,376B）→ 拔插 USB 冷启动；恢复后 stock 系统正常，`/mnt/imagefs/cpuap_00..22` 23 块与原备份 MD5 全部一致。
- **写 imagefs 的实操坑**：原 imagefs jffs2 约 98% 满，若「先覆盖写新块再删旧块」会 ENOSPC；必须**先删旧 `cpuap_*` 再上传新块**（`apply_imagefs.py apply` 已按此顺序实现）。failsafe 写完后回读校验可能因设备已重启导致连接重置而跳过，重启后需再 SSH `md5sum` 核对。另外设备软复位后不会重新枚举 USB，需要拔插一次冷启动。

### 3.7 调试构建 ≠ 普通构建（dbg29 的教训）

- 前三轮把「RAM 引导必需补丁」放进了 `DEBUG_USB_CONSOLE=1` 条件块，结果 `debug_console=false` 的普通内核（dbg29）启动后 USB 拓扑 60+240 秒完全不变——内核压根没跑起来：① 少了 hwlock bypass / timer ACK 限时 / clocksource 切换 / spi-nor 8MB id；② printk 仍会走 ttyS1 console 的无界 TXFF 忙等。
- 修法（dbg30）：`build-kernel.sh` 把 `# 6)`（hwlock/timer/clocksource）与 `# 7g)`（spi-nor 8MB id）移出 DEBUG 块无条件生效；新增 `# 2c)` 块给普通内核做 printk-console 解耦（见 3.2）。dbg30 普通内核真机启动成功：`19d2:0581` RNDIS 复合设备、Web 后台 200、8080 API 200。
- 另：`Linux-3.4.110-rt140` 与 `-dbg` 的 uImage 名不同；`ramboot_test.py` 用 `--debug-log` 才会去找 `0525:a4a8`，普通内核不会出现该 gadget（它跑原厂 android gadget，由 rootfs 配置成 `19d2:0581`）。

### 3.8 自编厂商 U-Boot：编译打通，以及 zloader/BootROM 验签链（2026-12-28）

- **构建产物**：`scripts/kernel/build-uboot-stock.sh` + `.github/workflows/uboot-stock.yml`（run 52234114335 成功）从公开树 `zx297520v3-mainline/u-boot`（master）用 gcc 4.9.2 `arm-linux-gnueabi-` 编出 UFI_MINI / 8MB 32K-NOR 版厂商 U-Boot：
  - `u-boot.bin` 244,948B；`compressed.bin` 155,312B；`uboot_flash.bin` 163,840B（0x28000，`sha256=6dbacff8c6cd94153c386e99d3b3253f9cbeec69242c1ae99fec705a90fd122d`）。
  - 打包布局与原厂一致：`[0x000..0x17f 全 0 的 384B 签名头区] + [0x180 起 64B uImage: name "ZX297520", load=ep=0x21ef0000, size=155312, hcrc/dcrc 正确] + [compressed stub + gzip(u-boot)] + 0xFF 补齐`；stub 前 0x60 字节与原厂 `compressed.bin` 完全一致。
  - 源码补丁：Makefile `GZIP=gzip -c` 且 `COMPRESSED_LDFLAG += -Wl,--build-id=none`；`spi-nor.c` 32K 表补 5 个 8MB NOR id；`config_defaults.h` 去掉 `CONFIG_ZX297520V3E_VEHICLE_DC`；`efuse.c` 的 `secure_verify()` 对 AP 镜像（`!rootfs_flag && !m0_flag && !zsp_flag`）直接返回 0；`include/config.h` 补 `UFI_MINI / UFI_MINI_32K_NOR / NOR_FLASH / JFFS2_COMPRESS`。
- **公开树缺失的 out-of-tree 头/宏（全部补在生成的 `include/dma_cfg.h`）**：`dma_cfg.h` 本体、`pub_flags.h`（`T_IMG_SIZE/T_FLAGS_INFO`）；IRAM 常量取自内核 `iomap.h` 或 zloader 反汇编——启动模式交接 `0x82002bc4`(ZLOAD 模式 0x12345678)/`0x82002bc8`(NOR 启动 0x55555555)、`POWERON_TYPE_ADDR=0x82002cc0`、`CFG_SECURE_PUK_ADDR=0x82002ccc`、`WDT_IRAM_BASE=0x82002dcc`（WDT_NV/PS/AP/PHY_SWITCH 等一组 0x82002dd0..dec）、`FB_REGSTER_FLAG=0x82002df0`、`M0_IMAGE_READY_FLAG_ADDR=0x82002df4`、`BOOT_FLAG_ADDR=0x82002df8`、`EXCEPT_FLAG_ADDR=0x82002dfc`、`MMC_FLAG_ADDR=0x82002e00`、`IRAM1_BASE_ADDR=0x82002400`、`IRAM_BASE_ADDR_OS_STATISTIC=0x82004c00`。
- **构建坑**：
  1. `u-boot.bin` 目标不依赖 `System.map`，脚本里 `ls ... System.map` 失败会让 set -e 直接退出（现象：日志末尾已 `compressed end!` 但 workflow exit code 2）；需单独 `make System.map || true`。
  2. Ubuntu 的 gcc/binutils 默认给链接产物加 `.note.gnu.build-id`，而 `compress/compressed.ld` 没放置该段 → ld 把 64 字节 ELF note 放在 `.text` 前面，`compressed.bin` 开头变成 `04 00 00 00 14 ... GNU ...` 而不是 ARM `mov r0,r0`（`0000a0e1`）。若不修，UBoot stub 在 0x21ef0000 执行到 note 数据必崩。加 `-Wl,--build-id=none` 并在脚本里断言 `compressed.bin[:4]==00 00 a0 e1` 即可。
- **关键障碍——原厂 zloader 也会验签 U-Boot（反汇编 `zloader.bin` 证实）**：
  - U-Boot 分区镜像前 384B 是 `[0x00..0x7f 公钥 E（全 0，仅 0x7c 处 0x00010001=65537）][0x80..0xff 1024-bit RSA 模数 N][0x100..0x17f RSA-1024 PKCS#1 v1.5 签名]`；`MD5(前 0x100 字节) == 711b719b 1dc2b555 2c4c0701 cf9b5fa2` 正好等于本机 efuse `puk_hash`。
  - zloader 的校验入口（反汇编基址 0x100000，文件偏移 0x10e8）：① 硬件 MD5 算镜像头前 0x100B，与 efuse `puk_hash` 比较（失败 `Puk hash verify fail!`）；② 用头里的 `(e,N)` 做 RSA 解出签名，比较其末 16B 与 `MD5(uImage 头 64B + payload)`（载荷从 RAM `load-0x40` 处、长度 `size+0x40`；失败 `SignImage Verify Fail!`）；③ 全过才跳到 uImage `ep`。本机 `secure_flag=0xf86309ff`（低字节 0xFF）+ puk_hash 非零 → 校验开启。`EFUSE_BYPASS` 位（`0x140140` bit0，实测读 0、写不进）在 zloader 里只切换哈希来源（efuse 还是内置副本，值相同），**不会跳过 RSA 校验**。
  - 因此只把 `uboot` 分区换成自编（384B 全 0 头）必然被 zloader 拒绝（表现预计是白灯无输出；`uboot-mirr` 回退同样会验签）。zloader 自身也是同样格式签名（头 0x10..0x10f 为 E/N、0x110..0x18f 为签名），且 BootROM 在 fused 设备上对 flash 里的 stage1 也做 MD5+RSA 验签（见 rva3/CVE-2026-40003 分析：`verify_and_jump(Header*)`，验不过会回退 USB 下载模式）→ 直接改 zloader 也大概率被 BootROM 拒绝，需要实机验证并准备回滚。
- **从 stock 内核直接擦写受保护分区（实测可行，免短接）**：stock 内核 `/dev/mtd0..5` 全在、`MEMGETINFO flags=0xc00`、erasesize 0x8000；但 `spi-nor.c` 的 `read_only_partiton_check()`（`partition_guard.c`：`zloader`/`uboot`）会让 `MEMERASE` 返回 EROFS。mtdchar 有自定义 ioctl `WRITEENABLE=_IOR('M',24,int)`（`0x80044d18`）→ 置全局 `g_zload_read_only_flag=1` 后该检查直接 return 0；用静态 ARM 小工具 `mtdtool`（先 ioctl WRITEENABLE，再 MEMERASE + write）已实测把原 `uboot` 分区原样重写并回读 md5 一致（`b94738c7…`，未重启）。`/dev/mem` 亦可 mmap 读写寄存器（读 efuse 0x121b040=0xf86309ff 正常）。
- **实机验证结果（2026-12-28 14:00，BootROM 确实拒绝改过的 zloader）**：
  - 用 `mtdtool` 把 patch 过验签入口的 zloader（`0x10e8: f0 b5 b8 b0 → 00 20 70 47` = `movs r0,#0; bx lr`）写入 `/dev/mtd0` 并回读一致（`md5=a41b16a0…`），软件 `reboot` 后**断电重上电 → 出现 `19d2:0256` DL1/DL2 端口（未短接）**：BootROM 验签失败自动回退 USB 下载模式，改 zloader 的路走不通。
  - **回退下载模式的 `0x5A` 握手窗口只在重新上电后短暂存在**：上电 2 分钟后再发 `0x5A` 没有任何回应（`try_sync_with_host` 收不到同步字节会打印 TIMEOUT 并退出 `usbdl_init`）。必须**端口一出现就立刻连续发 `0x5A`**：`ramboot/fast_ramboot.py`（每 20ms 轮询 DL1、端口打开后连续 `0x5A`→`0xA5`，成功后在同一串口句柄上直接跑完 Joselito/exploit→stage1→stage2）在拔插后 14s 枚举完成、握手 0.0s 成功并自动载入 `uboot_failsafe`（Web Failsafe 上线）。以后凡是 reload/改 flash 导致 BootROM 回退下载模式的情况，都应先起这个快速握手脚本再给设备上电。
  - 随后用 `zx_rescue.py flash device_full_now.bin --part full --no-ramboot --yes` 整片恢复（上传 MD5 `1abca8a2…` 一致，erase 27.9s / write 20.7s）；该备份中 zloader 为原厂未改版本（`md5=717e77624d32ac843d9c032f1722089e`）、uboot 为原厂。拔插冷启动后 stock 系统正常（`3.4.110-rt140`，SSH/HTTP 在线）；SSH 读回 mtd0..4 MD5 与备份逐字节一致：`mtd0=717e7762…`（原厂 zloader）、`mtd1=3d482bc0…`、`mtd2=b94738c7…`（原厂 uboot）、`mtd3=5a8509e4…`（原厂 imagefs）、`mtd4=513f7eb0…`（rootfs）；仅 mtd5 userdata 因正常启动写入而不同。
  - **结论**：`zloader` 与 `uboot` 两级都有签名链（BootROM 验 zloader，zloader 验 U-Boot），`EFUSE_BYPASS` 亦不能关掉 RSA 校验，efuse 已烧写且不可逆。**「换自编 U-Boot + 原厂 zloader」直接刷 flash 的路线不可行**；要 flash 启动自编内核需另想不带签名校验的路径（如利用 openloader 常驻/改启动链，或接受 RAM 引导）。

### 3.9 路线 2：绕过 secure_verify 后冷启动失败——根因是自编 lzma 块带 EOS 标记（2026-12-29）

- **stage-1 流**（`fw/work/ramboot/mk_bypass.py` → `bypass/cpuap_00.lzma`，428B lzma / 820B 流）：
  - 利用 stock `fs_load_arm_image_linux` 在验签**之前**就 `memcpy(ih_load-0x1c0, TEMP_LZMA, uncompresssize)`：取 `ih_load=ih_ep=0x21e22e70` → 落点 `0x21e22cb0` = stock `guiEfuseStatus`（`0x21e22cb0` 初值在镜像里就是 1，`efuse_get_data()` 运行期改写它）。
  - 流布局：`0x000` 写 1（`guiEfuseStatus=1` → 跳过 `secure_verify`）；`0x004..0x180` 原样保留 stock `.data`（`guiOtpStatus`/`g_RxBuf`/`gGpioInfoTable` 前段）；`0x180` 假 uImage 头（size=372、load=ep=`0x21e22e70`、hcrc/dcrc 用 zlib crc32、os=5/arch=2/type=2/comp=0）；`0x1c0` ARM stub。
  - 流格式与原厂 `cpuap_00.lzma` 对照验证：原厂流解压后 `IH_MAGIC` 也在 `0x180`（`psImgHdrOld = TEMP_LZMA + 0xa0+0xa0+0x40`）、`ih_load=ih_ep=0x20448000`、`dcrc(0xb26c6c03) == zlib.crc32(Image)`，总长 `0x1c0+size` 一致 → 我们的 `pack_cpuap.py` 内核流（`384B 头 + 64B uImage 头 + Image`）与 loader 预期完全一致。
- **stock 执行链**（`stock_uboot_raw.bin` 反汇编核对）：`sys_entry` → `boot_entry()` → `fs_load_arm_image_linux("cpuap")`：解压 stage-1 → 写 `0x21e22cb0` → `guiEfuseStatus!=0` 跳过验签 → `strncmp("cpuap","cpucap",6)!=0` 分支：`bi_boot_params=ep-0x7f00`、`sys_ddr_kernel_start=ep-0x8000`、`sprintf(" bootm 0x%0x", ih_load-0x40)` + `setenv("bootcmd", ...)` → `crc32(0,ep,size)==ih_dcrc` → 返回 → `add_partition_to_bootargs()` → `main_loop()` 用 hush `parse_string_outer(bootcmd, 3)` 跑 `bootm 0x21e22e30` → `bootm_load_os` 走 XIP → `do_bootm_linux`（`0x21df1730`：flag 必须 0/0x80；`machid=bd->bi_arch_number=0x1d63`；ATAG 写到 `bi_boot_params`；`cleanup_before_linux` 关 MMU/cache/TLB，`r8=gd` 保留）→ `blx ep` 进 stub → stub `blx fs_load_arm_image_linux("kern")`（同名函数，验签仍跳过；置 `bi_boot_params=0x20440100`、`sys_ddr_kernel_start=0x20440000`、`bootcmd=" bootm 0x20447fc0"`）→ `run_command("bootm 0x20447fc0")`（stock `run_command`@`0x21df98c8`、`setenv`@`0x21df477c`、`sprintf`@`0x21e117c0` 均可重入）。
  - 细节：第一次 `bootm`（假头）的 `do_bootm_linux` 会把 ATAG 写到 `0x21e1af70`（stock rodata 的 nand 帮助串里），仅破坏帮助文本，无害；`do_bootm` 传 `flag=0` 给 `boot_fn` 所以 `do_bootm_linux` 不会提前 return；假头 `load==image_start` 走 XIP，`BOOTM_ERR_OVERLAP` 对 legacy 非 MULTI 只静默继续。
- **实测（2026-12-28）**：21 块写入 imagefs、md5 全对，冷启动仍白灯、无任何 USB 枚举（第一次旧 stub、第二次已加 `setenv("bootargs", ...)` 都失败）。
- **真正的根因：自编 LZMA 块带 EOS（流结束标记），被 stock `lzma_decompress()` 判失败**：
  - stock `drivers/misc/lzma.c` 的 `lzma_decompress()`：`LzmaDecode(cpage_out,&dl,data_in,&sl,props,5, LZMA_FINISH_ANY, &status, ...)`，随后 `if (ret != SZ_OK || status == LZMA_STATUS_NOT_FINISHED || dl != destlen) return -1;`。
  - `fs/jffs2/LzmaDec.c`：`LZMA_FINISH_ANY` 下解码到 `dicPos == dicLimit` 时，只有 `remainLen==0 && code==0` 才给 `LZMA_STATUS_MAYBE_FINISHED_WITHOUT_MARK`（通过），否则给 `LZMA_STATUS_NOT_FINISHED`（失败）；只有真的解到 EOS 标记才给 `FINISHED_WITH_MARK`。
  - 原厂块由 SDK `LzmaEnc_MemEncode(..., writeEndMark=0, ...)` 生成：**无 EOS**，头部 8 字节写真实未压缩长度，解码到 destlen 时 `code==0` → 通过。用 python 验证：原厂 `imagefs_backup/cpuap_00.lzma` 原始流解码 `eof=False, needs_input=True`；我们此前用 python `lzma`（liblzma 总是写 EOS）生成的 `bypass/cpuap_00.lzma`、`bypass/kern_*.lzma` 全部 `eof=True` → 解码器在 `dicPos==destlen` 时 `code!=0` → `NOT_FINISHED` → `lzma_decompress` 返回 -1 → `fs_load_arm_image_linux` 返回 -1 → `bootcmd` 从未设置 → `main_loop()` 空转 → 白灯无 USB。这也解释了为什么早先直接把 20 块 dbg30 写进 imagefs（`apply_imagefs.py`）同样白灯。
  - 修法：改用 LZMA SDK 自带的 `lzma.exe`（25.01，`bin/x64/lzma.exe`，放于 `fw/work/ramboot/_sdk/`；不加 `-eos`）压缩：`lzma.exe e in out -d19 -fb128 -mfbt4 -a1 -lc3 -lp0 -pb2` → prop `0x5d`、dict 524288、真实 usize、无 EOS。`mk_bypass.py` 与仓库 `scripts/kernel/pack_cpuap.py` 均已改为调用它（后者支持 `--lzma-exe` / `$LZMA_SDK_EXE`，找不到则报错退出），并在打包时自检 `eof==False` 且解压回原文。新 `bypass/`：cpuap_00 428B + kern_00..19 共 1,905,096B（合计 1,905,524B，比旧包略小）。
- **次要问题（真实存在，已一并修掉）**：原厂内核 Image 内置 `CONFIG_CMDLINE="root=/dev/mtdblock4 rootfstype=squashfs"`（stock 内核流 offset `0x510520` 的字符串 + 256B `default_command_line` 缓冲证实），所以 stock `add_partition_to_bootargs()`（`0x21e07564`）只拼 `console=ttyS1,921600 no_console_suspend mtdparts=spi-nor-dt:32k@0x0(zloader),224k@0x8000(nvrofs),160k@0x40000(uboot),4224k@0x68000(imagefs),3168k@0x488000(rootfs),384k@0x7a0000(userdata) boot_reason=N system=normal`（**无 `root=`**）；dbg30 内核 `CONFIG_CMDLINE=""` → 即使加载成功也会 `VFS: Cannot open root device` panic → 白灯、无 USB（`19d2:0581` 由 rootfs 的用户态/模块拉起）。RAM 引导（dbg30）能进系统，是因为 `build-uboot.sh` 的默认 env 里手写了 `root=/dev/mtdblock4 rootfstype=squashfs`。因此 stub 在 `fs_load("kern")` 后、`run_command("bootm")` 前仍保留 `setenv("bootargs", <RAM 引导同款完整串>)`（`root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600 no_console_suspend mtdparts=spi-nor-dt:... boot_reason=0 system=normal`）。新 stage-1：stub 372B，流 820B，覆盖 `0x21e22cb0..0x21e22fe3`（多覆盖了 `gGpioInfoTable` 的 `nand_wp`/`nand_data0..4` 表项，SPI-NOR 板不用，无害）。
- 待实机验证：恢复原厂 imagefs → 进 stock 系统 → `apply_bypass.py apply`（新无 EOS 块）→ 冷启动，观察 `19d2:0581`。

### 3.10 自编内核下 SSH（dropbear）连一次就崩：CONFIG_ARM_THUMB=n 与 Thumb-2 用户态（2026-12-31）

- **现象**：dbg31 冷启动后 22 端口 dropbear 在客户端连接/会话结束时监听进程消失；`/etc_rw/.dbx2.exit` 记录全是 `rc=139`（SIGSEGV）。会话子进程仍能服务本次会话，退出后无人 accept；端口仍 LISTEN（子进程继承 fd）但新连接超时。此前误判为“开机 ~20s 后必死”，实为等待脚本一连上就触发。
- **取证手段**：
  - dropbear 自己把 core 限成 0（vaddr `0x2bbd8` 处 `bl setrlimit64(RLIMIT_CORE,{0,0})`，文件偏移 `0xbbd8` 的 `98 24 00 eb` 改成 `mov r0,r0`=`00 00 a0 e1` 得到 `dropbear_nocore`）。
  - rc.local 里 `echo /tmp/core.%p > /proc/sys/kernel/core_pattern`，`ulimit -c 512`，以 `-F` + `while true` 重拉循环起副本（改名 `/tmp/dbx3 -p 3334`）。每次连接产生两个 core：监听父 217088B（SIGSEGV，pc=`0x2e030`，cpsr=`0x40000030`）与会话子 311296B（SIGILL，pc=`0x2ace0`，cpsr=`0x30`）。
  - 解析 `NT_PRSTATUS`：ARM `elf_prstatus` 在 32 位下 `pr_reg` 偏移 72，`uregs[0..15]=r0..pc`、`uregs[16]=cpsr`；sigframe 魔数 `0x5ac3c35a` 位于 sp（handler 入口 sp=&sigframe，还没压栈）。
  - 注意 busybox **没有 `dd` applet**，`dmesg` 也没有；ARM 3.4 内核没有 `/proc/sys/debug/exception-trace`，用户态段错误不进 printk，只能靠 core。
- **根因**：两个 core 的 cpsr 都带 T 位，lr 都是 `libc+0xbc70`（`mov r7,#0x77; svc 0` = sigreturn restorer），sigframe 里保存的被中断上下文 `pc=libc+0xe07e`（T=1）→ 信号到达时进程正在 libc 的 **Thumb-2** 代码里（`libc+0xe058` 起是 `push.w/cbnz/mov.w`，`movs r7,#0x8e; svc 0` 是 `select` 包装）。而 `arch/arm/configs/zx297510ufi_defconfig` 写死 `# CONFIG_ARM_THUMB is not set`：`arch/arm/kernel/signal.c: setup_return()` 的 `#ifdef CONFIG_ARM_THUMB` 分支不执行，信号投递时**不清/不设 PSR_T_BIT**，直接继承被中断上下文的 T=1；dropbear 的信号处理器（SIGCHLD 等）是 ARM 代码 → 以 Thumb 状态执行垃圾指令 → SIGSEGV/SIGILL。`CONFIG_ARM_THUMB=n` 同时还会剥掉 `HWCAP_THUMB`（`setup.c`）。
- **修复**：`scripts/kernel/uz901_8m.fragment` 增加 `CONFIG_ARM_THUMB=y`（commit `d9db7f3`，Actions run `52888434396`，Image sha256 `08bcc023...`，产物目录 `kernel_dbg32`）。`mk_bypass.py`（`BYPASS_KDIR=kernel_dbg32`）生成 21 块后写入 imagefs。
- **刷写注意**：`apply_bypass.py` 在会崩的 SSH 上会因「一个连接开多个 channel」在 prep（已删旧块）之后断开，导致 imagefs 暂时没有任何 kern 块。补救：rc.local 的 3333 重拉循环上**每个文件一个连接**（`upload_3333.py`：`cat > /mnt/imagefs/<name>` + stdin 发送 + `md5sum` 校验 21/21）成功写入；同时把 `core_pattern` 改为 `/dev/null` 防 tmpfs 被 core 填满。
- **验证**（`verify_dbg32.log` / `final_check*.log`）：`uname -a` = `3.4.110-rt140 #2 PREEMPT RT Thu Dec 31 02:46:22 UTC 2026 armv7l`；连续 12 次连接/断开全部成功且监听 PID 827 始终不变；20s 长会话期间与结束后再连 5 次全部成功；4 路并发成功；`.dbx2.exit` 0 行；`/tmp` 无 core。删除测试用 `/etc_rw/rc.local` 后再做 8/8 连接 + 15s 会话验证通过。
- **设备清理**：删除 `/etc_rw/rc.local`、`.dbx2.exit`、`/etc_rw/uz901/dnsmasq.d/30-user.conf`、`/tmp/dbx*`、`/tmp/core*`，并 `kill -9` 掉 rc.local 起的 `/tmp/dbx2` 循环与采样器（`10-adblock.conf` 是正常配置，保留）。

## 4. 复现与工具清单

| 工具/文件 | 用途 |
|---|---|
| `scripts/kernel/build-kernel.sh` + `uz901_8m.fragment` / `uz901_8m_debug.fragment` | 构建普通/调试内核（Actions `build.yml`，`debug_console` 输入） |
| `scripts/zx_fast_ramboot.py` | 快速 BootROM 握手 + RAM 引导：端口一出现就每 20ms 连发 `0x5A`（应对 BootROM 回退下载模式时短暂的 sync 窗口），成功后在同一串口句柄跑完 exploit→stage1→stage2，自动等 `192.168.72.1` |
| `scripts/kernel/ramboot_test.py --uboot u-boot_state.bin --kernel uImage_20448000.bin [--debug-log FILE] [--debug-log-seconds N]` | RAM 引导 + YMODEM 加载 + bootm；调试内核会自动等 `0525:a4a8` 抓日志 |
| `scripts/kernel/build-uboot.sh` + `.github/workflows/uboot-ramboot.yml` | 构建 mainline U-Boot（`1337:0042` ACM 控制台，`loady 0x21000000`） |
| `u-boot_state.bin` / `uImage_20448000.bin` | 本地实验产物：U-Boot 镜像、自编内核的 uImage（64B 头 + 原始 Image，`load=ep=0x20448000`；用 `scripts/kernel/mkprobe_uimage.py <Image> <out> 0x20448000 <name>` 打包） |
| `ramboot_test.py` 的步骤 | ①（可选）整片 8MB 备份；② BootROM → openloader → U-Boot；③ U-Boot ACM 串口 `loady` + YMODEM；④ `bootm` + USB 拓扑监视 |
| 调试内核的观测 | 环 status `ZXD1`（head/tail/sent）+ initcall 追踪 `ZXIC <fn>`/`ZXIR <fn> <ret>`（dbg21 起）+ `ZXM basic_setup_done/entering init_post/initmem_freed` + `ZXP`（dbg23 的 PM 子步骤） |

**定位一个「启动到一半停住」问题的顺序（实战有效）**：
1. 先抓完整日志（无 UART 用 USB 调试内核；注意 panic 会杀 USB，必要时 park）。
2. 看最后一条 `ZXIC` 有没有配对 `ZXIR` → 得到卡住的 initcall 地址 → 用对应版本 `System.map` 解析符号（**务必取同一次构建的 System.map**）。
3. 反汇编该函数确认卡点（如 `msleep`/自旋/`printk`/外设寄存器等），再决定打补丁。
4. 若日志在环里截断：确认 `head` 是否停滞、USB 是否还枚举——区分「内核死」与「传输慢」。
5. 修复后先确认普通构建也带有该修复（别只修调试内核）。

## 5. 验证方法（没有 TTL 时的「眼睛」）

- **USB 拓扑时间线**（普通内核，dbg29/30 用的方法）：`bootm` 后 `1337:0042`（U-Boot ACM）消失 = 内核接管 USB；随后出现什么设备由 rootfs 配置决定。本机定制 rootfs 为 `19d2:0548` → `19d2:0581`（ZTE 复合 RNDIS+AT/LOG）；若设备变砖/内核没跑，`1337:0042` 会一直挂着。
- **主机网络侧**：RNDIS 网卡拿到 `192.168.100.100/24`，网关 `192.168.100.1`；`curl http://192.168.100.1/index.html` 返回自建后台页；`:8080/api/state` 需登录（口令 `12345678` md5 变换）；`uname -a` 的构建时间/版本号可确认跑的是哪次构建的内核。
- **调试内核侧**：USB `0525:a4a8` → CDC-ACM，重放流里搜关键字（`HS25LQ64A`、`Mounted root`、`wlan0: AP started`、`ZXIR c0... 0`、`oops`/`panic`/`park`）。
- **hub_watch.ps1**（早期无日志阶段）：60ms/12ms 轮询 hub 端口状态，把 USB 断连/重连画成时间线；后来仅在需要「看 USB 是否被内核复位」时用。

## 6. 风险与下一步

1. **把自编内核写进 flash 的 imagefs（`/mnt/imagefs/cpuap_*.lzma`）**：
   - stock U-Boot 的 `fs_load_arm_image_linux` 按 `/cpuap_%02d.lzma` 从 0 递增读到「文件缺失」即止，所以新包只有 20 块时必须同时**删除旧 20..22 块**，否则末尾会混入旧内核分块导致解压/校验失败。
   - 流程：先 `apply_imagefs.py check`（只读确认挂载与现有文件）→ `backup`（把原 23 块下载到本地留底）→ `apply`（remount rw、上传新块、删多余块、回读校验）。
   - **风险**：内核位于 imagefs，如果新内核无法启动，系统无法自行回滚；恢复路径只能是 BootROM 短接 + uboot_failsafe / 编程器（现有 `zx_rescue.py` 的 failsafe 流程只封装了 mtd4 写入，mtd3(imagefs) 的写入方式需先验证），或拆 flash 用编程器写回整片备份。因此**在写入前必须确认设备已能稳定进入 BootROM 下载模式**，并准备好整片 `backup_8M.bin`。
   - 备选：先把根分区/内核放在可回滚的介质或保留原厂内核对 SSH 等做用户态增强，不急于动 imagefs。
2. **SSH 问题（已解决，2026-12-31）**：根因是 `CONFIG_ARM_THUMB=n` 与 Thumb-2 用户态（uClibc）不兼容导致 dropbear 信号处理器以 Thumb 状态执行而崩（详见 3.10）；fragment 加 `CONFIG_ARM_THUMB=y` 后 dbg32 上 SSH 连续连接/长会话/并发均稳定。
3. **4G/AT**：公开源码树缺原厂闭源 `cpko`（`cpko_stub.c` 49 个 weak 桩）；若要求 LTE 可用，参考 OpenWrt 社区路线（主线内核 + 自实现协议逻辑/SRS 或原厂 blob shim，见 `p2-kernel-build.md` 7.1），不属于当前 vendor 3.4 内核修补的目标。
4. **WiFi 实机接入**：dbg28 已证明 SDIO 固件加载、AP 启动、WPA key 下发与 br0 转发；还需做一次真实 STA 接入 + 上网吞吐/稳定性验证（以及 hostapd/dnsmasq 配置与 4G WAN 上行的联动）。
5. **调试补丁与普通补丁分离**：保持「RAM 引导必需修复无条件生效、调试专用（bootlog/gadget/park/initcall 追踪）只在 `DEBUG_USB_CONSOLE=1`」的原则，避免 dbg29 的回归。
6. **文档与版本**：每次实机验证后就地更新 `docs/p2-kernel-build.md` 第 8 节时间线与本文的成果表；刷机前先备份整片与 imagefs 分块；记录每次构建的 commit / run id / Image sha256，便于复现。
