# UZ901 硬件档案（原厂内核实测采集，2026-12-31）

> 采集环境：已切回原厂内核（`Linux UZ901 3.4.110-rt140 #2 PREEMPT RT Fri Mar 28 07:42:52 Asia 2025 armv7l`），
> debugfs 已挂载，全部为只读查询。原始输出在 `fw/work/ramboot/hw_stock/*.txt`（本机工作树），
> 采集脚本 `scripts/kernel/collect_hw.py`。
>
> 原厂内核**没有设备树**（`/proc/device-tree`、`/sys/firmware/devicetree` 均不存在），是板级文件
> （board file）方式；以下信息用于后续编写主线内核（Dösinger 树）的 UZ901 DTS。

## 1. 启动参数与分区

```
root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600 no_console_suspend
mtdparts=spi-nor-dt:32k@0x0(zloader),224k@0x8000(nvrofs),160k@0x40000(uboot),
4224k@0x68000(imagefs),3168k@0x488000(rootfs),384k@0x7a0000(userdata)
boot_reason=0 system=normal
```

| mtd | 名称 | 大小 | 偏移 | 擦除块 | 文件系统 | 说明 |
|---|---|---|---|---|---|---|
| mtd0 | zloader | 32 KB | 0x000000 | 32 KB | 裸 | BootROM 第一阶段引导 |
| mtd1 | nvrofs | 224 KB | 0x008000 | 32 KB | jffs2 (zlib) | NV 参数（只读挂载 `/mnt/nvrofs`） |
| mtd2 | uboot | 160 KB | 0x040000 | 32 KB | 裸 | 原厂 U-Boot |
| mtd3 | imagefs | 4224 KB | 0x068000 | 32 KB | jffs2 (lzma) | 内核分块 `cpuap_00..22.lzma`、基带固件 `cpuphy_00..08.lzma`、`evb_cpurpm.img`、`nvrwall.bin`/`nvrwoall.bin`/`nvrwall.hash`、`fotaflag` |
| mtd4 | rootfs | 3168 KB | 0x488000 | 32 KB | squashfs | 根文件系统（只读） |
| mtd5 | userdata | 384 KB | 0x7a0000 | 32 KB | jffs2 (lzma) | `/etc_rw`、`/mnt/userdata` |

NOR 芯片 ZD25LQ64A（8 MB，SPI NOR，quad：sfc_cs/sclk/data0..3）。

## 2. CPU / 内存

- CPU：Cortex-A53 r0p4（MIDR `0x410fd034`），ARMv7-A 单核；`Features: swp half thumb fastmult edsp tls` —— **无 VFP/NEON**。
- `MemTotal: 22116 kB`（32 MB RAM 中 AP 侧可见约 21.6 MB；其余被 ZSP/基带/保留区占用）。
- System RAM：`0x20440000-0x21ffffff`（iomem）；`memblock reserved`：
  `0x20444000-0x20447fff`、`0x20448160-0x20a25dd7`（内核代码/数据）、`0x21e2d000-0x21e2efff`、
  `0x21e2fe40-0x21e3ffff`、`0x21fff000-0x21ffffff`。
- 内核代码 `0x20448000-0x209440ff`，数据 `0x2095c000-0x20a25dd7`（uImage load/entry `0x20448000`）。

## 3. 外设寄存器（/proc/iomem）

| 地址 | 设备 | 备注 |
|---|---|---|
| `0x01408000-0x01408fff` | `zx29_uart.1` | 控制台 ttyS1，IRQ 33，921600 |
| `0x01500000-0x0153ffff` | `zx29_hsotg.0` | USB OTG（dwc_otg，UDC） |
| `0xf8432000-0xf8432fff` | `zx29_i2c.0` | IRQ 43 |
| `0xf8610000-0xf8610fff` | `zx29_sd.0` | mmc0（SDIO WiFi），IRQ 48 |
| `0xf8611000-0xf8611fff` | `zx29_sd.1` | mmc1，IRQ 45 |
| `0xf8901000-0xf8901fff` | `zx29_dma.0` | IRQ 70 |
| `0xf8a07000-0xf8a07fff` | `spi_nor_reg` | SPI NOR 控制器，IRQ 106 |
| `0xf8a09000-0xf8a09fff` | `zx29_i2c.1` | IRQ 42 |
| `0xf8a0e000-0xf8a0efff` | `zx29_ap_wdt.0` | AP 看门狗 |

## 4. 中断（/proc/interrupts）

| IRQ | 名称 | 说明 |
|---|---|---|
| 33 | uart-zx29 | 串口 |
| 42 / 43 | zx29_i2c.1 / zx29_i2c.0 | I2C |
| 45 / 48 | dw-mci | mmc1 / mmc0 |
| 49 / 50 | RpMsgPHY / RpMsgM0 | 基带 rpmsg |
| 51 | zx29_tick_irq | 系统 tick |
| 52 | wake_timer | |
| 53 | Timer4 | |
| 70 | zx29dma | DMA |
| 73/74/75 | dwc_otg_pcd / powerdown_up / powerdown down | USB |
| 80 | Uicc | SIM 接口 |
| 83 | ext8in1 | |
| 84 | zx234290 | PMIC（MFD） |
| 86 | Sim_inout | |
| 88 | sd_detect | SD 卡检测 |
| 89 | kpd_reset | 按键 |
| 98 / 102 / 103 | LTE_LPM / W_LPM / Edcp | 基带 |
| 106 | spi-nor | SPI NOR |
| 136/137/144/147/148 | zx234290-regulator ldo/buck fault、zx234290-rtc alarm/min/hour | PMIC 子中断 |

## 5. 平台设备与驱动（/sys/bus/platform）

设备：`alarmtimer leds-gpio.1 regulatory.0 spi-nor-dt zx234290-gpadc zx234290-regulators
zx234290-rtc zx29_ap_wdt.0 zx29_dma.0 zx29_gpio zx29_hsotg.0 zx29_i2c.0 zx29_i2c.1
zx29_keypad_int zx29_sd.0 zx29_sd.1 zx29_uart.1`

驱动：`alarmtimer leds-gpio mtd-ram physmap-flash spi-nor-dt zx234290-rtc zx29_dma zx29_gpio
zx29_hsotg zx29_i2c zx29_keypad_int zx29_sd zx29_uart`

注意：原厂 SPI NOR 用的是自定义平台设备 `spi-nor-dt`（不是 Linux `spi_master`/`spi-nor` 框架），
寄存器基址 `0xf8a07000`，IRQ 106，分区表来自 cmdline `mtdparts=spi-nor-dt:...`。
主线（Dösinger 树）目前只有 QSPI 控制器（NAND 用），**NOR 需要新写/适配**。

## 6. GPIO（`/sys/kernel/debug/gpio`，GPIOs 0-135，控制器 `zx29_gpio`）

| GPIO | 名称 | 方向/电平 | 用途 |
|---|---|---|---|
| 33 | uart1_rxd | in hi | 调试串口 RX |
| 34 | uart1_txd | in hi | 调试串口 TX |
| 40 | sim_hotswap | out hi | 也被注册成 LED `sim_hotswap` |
| 43 / 44 | zx29_i2c.0 | in hi | I2C0 SCL/SDA（PMIC） |
| 45 / 46 | zx29_i2c.1 | in lo | I2C1 SCL/SDA |
| 49 | usim_in | in hi | SIM 插入检测（SIM_inout IRQ 86） |
| 51 | sd_detect | in lo | SD 检测（IRQ 88） |
| 52 | kpd_reset | in hi | 按键复位（IRQ 89） |
| 66-71 | sd0_clk/cmd/data0..3 | | mmc0（SDIO WiFi） |
| 72-77 | sd1_clk/cmd/data0..3 | | mmc1 |
| 85 | aic_mifi_en | out hi | AIC8800 使能 |
| 93 | sfc_cs | in hi | SPI NOR CS |
| 94 | sfc_sclk | in lo | SPI NOR SCLK |
| 95-98 | sfc_data0..3 | in hi | SPI NOR 数据（quad） |
| 123 | wifi_led | out hi | LED |
| 124 | modem_r_led | out lo | LED |
| 125 | modem_g_led | out lo | LED |
| 127 | sim_switch_a_ctrl | out lo | 也被注册成 LED |
| 130 | aic_mifi_power_en | out hi | AIC8800 电源使能 |

## 7. LED（`/sys/class/leds`，驱动 `leds-gpio`，max_brightness 255）

| LED | 触发（可用） | 当前 trigger/brightness |
|---|---|---|
| wifi_led | none/mmc0/mmc1/timer/rfkill0 | none / 1 |
| modem_g_led | 同上 | none / 0 |
| modem_r_led | 同上 | timer / 1（有 delay_on/delay_off） |
| sim_hotswap | 同上 | none / 0 |
| sim_switch_a_ctrl | 同上 | none / 0 |

即：5 路全部是 GPIO LED（gpio 123/125/124/40/127），主线用 `gpio-leds` 节点即可复现。
原厂内核的 UFI LED 驱动（自编内核缺失项）实际就落在这 5 个 gpio-led 上。

## 8. I2C 与 PMIC（zx234290）

- `i2c-0`（`0xf8432000`，IRQ 43）上有从设备 `0-0012`：`name=zx234290`，`MODALIAS=i2c:zx234290`
  （7 位地址 0x12），驱动 `zx234290`（MFD）。
- MFD 子设备：`zx234290-gpadc`（ADC，debugfs `pmu_zx29/adc0..2`）、`zx234290-regulators`（LDO/BUCK，
  故障中断 136/137）、`zx234290-rtc`（RTC，alarm/min/hour 中断 144/147/148，`/sys/class/rtc/rtc0` 名称 `zx234290`）。
- `i2c-1`（`0xf8a09000`，IRQ 42）无可见从设备。
- `/sys/class/regulator`、`/sys/class/power_supply` 在原厂内核里都不存在（电源/电池状态走私有接口）。
- 主线状态：`zx234290` PMIC 驱动**尚未支持**（Dösinger README 列为 unsupported：PMIC、SIM 卡供电、电池、RTC）。
  这是 UZ901 主线化的必补项之一。

## 9. SDIO WiFi（AIC8800）

- `mmc0:9f95:1`：`SDIO_ID=C8A1:C08D`，class 07，驱动 `aicwf_sdio`；
  `mmc0:9f95:2`：`SDIO_ID=C8A1:C18D`。
- 原厂驱动模块实例 `aic8818_fdrv`（RWNX，cfg80211/mac80211），`/sys/class/ieee80211/phy0`，
  接口 `wlan0` 与 `wlan0-vxd`（AIC 虚拟设备），hostapd 用 `/etc_rw/wifi/hostapd.conf`。
- 固件：`zte_amt` 启动日志 `LoadWifiFirmwareThread: load AIC_8800DW firmware success!` → 芯片为
  **AIC8800DW**（SDIO 变体，非 DC/D80）。
- 电源/使能：GPIO 85 `aic_mifi_en`、GPIO 130 `aic_mifi_power_en`（均 out hi）。
- 主线状态：主线无线树 2026-12 的 aic8800 SDIO 驱动只支持 D80/D80N 且**仅 station 模式**；
  出树 aic8800 驱动（goecho/asanrivas/shenmintao 等）支持 DC/DW/D80、SDIO+USB、内核 3.x–7.1，
  有 OpenWrt 构建说明，是 UZ901 主线 WiFi-AP 的现实候选（需验证 DW + AP + 32MB 内存）。

## 10. USB gadget

- `zx29_hsotg.0`（dwc_otg，`0x01500000`，IRQ 73/74/75），UDC `zx29_hsotg.0`。
- `g_android`：`/sys/class/android_usb/android0/functions = rndis,diag,adb,serial`，`state=CONFIGURED`。
- 网络接口 `usblan0`（RNDIS），串口 `ttyGS0..3`（gadget serial），字符设备 misc `android_adb`、`android_mbim_*`。
- 主线可用 CDC-ECM/ACM/NCM（社区已验证）；RNDIS 需 `u_ether`/`g_ether` RNDIS 支持（内核 CONFIG_USB_CONFIGFS_RNDIS）。

## 11. 按键 / 输入

- `zx29_keypad_int` → `/dev/input/event0`，`KEY=400000`（bit 22），EV=100003；IRQ 89 `kpd_reset`，GPIO 52。
  具体键码/按键数量待进一步确认（EV_KEY 的位图仅 1 位）。

## 12. 串口 / tty

- `ttyS1`（4,65）= 控制台，`0x01408000`，IRQ 33，921600 8N1（cmdline `console=ttyS1,921600`）。
- 仅暴露 `ttyS1`（无 ttyS0）；gadget 串口 `ttyGS0..3`。

## 13. 基带 / LTE 侧（主线化最难点）

- 设备节点：`/dev/at_ps`（255,0，`zx_at`）、`/dev/cpnv`（250,0）、`/dev/rpm0`（251,30）、`/dev/rpm1`（251,31）。
- 模块实例：`zx_at`、`rpmsg_sim`、`zx_suspend`、`zx_cpuidle`、`zx234290`、`ppp_mppe` 等。
- 内核线程（cpko/PS 侧）：`Timer_ScheduleT`、`rpMsg_Hisr`、`WDpram_Hisr`、`thread1..4`、`task_zusat`、`ATI`、
  `task_zpsi2`、`ShellTaskName`、`UICCMng`、`L1E`、`task_stm`、`LTE_ASYNC_INTHI`、`LTE_LPM_INTHISR`、`EL2` 等。
- 中断：49 `RpMsgPHY`、50 `RpMsgM0`、98 `LTE_LPM`、102 `W_LPM`、103 `Edcp`、80 `Uicc`、86 `Sim_inout`。
- 固件/参数（imagefs）：`cpuphy_00..08.lzma`（基带 PHY 固件）、`evb_cpurpm.img`（32,668 B，RPM）、
  `nvrwall.bin`/`nvrwoall.bin`/`nvrwall.hash`（NV 表）。
- 用户态：`zte_ufi`（拨号/管理，PID 629 常驻）、`goahead`（Web :80）、`hostapd`、`udhcpd`、`dnsmasq`、`dropbear`；
  原厂 `at_server` 在本定制 rootfs 未运行（`zte_amt -p 10027` 仅在 `bootmode=amt` 时启动）。
- 网络接口：`br0`（192.168.100.1/24）、`wlan0`、`wlan0-vxd`、`usblan0`、`wan1..wan8`（LTE 数据通道，当前 down）、`lo`、`ip6tnl0`、`sit0`、`teql0`。
- 当前状态（本次原厂内核启动 ~3 分钟）：`基带 网络 Limited Service 信号 无 数据 未连接 IP 无 IMEI 868094071652980`
  —— 与 `docs/uz901-toolbox.md` 里早先原厂基线快照一致（当时 uptime 1:19:08 也是同样状态），
  属于 SIM/信号环境问题，不是切回导致的回归。`/dev/at_ps` 直接写 `AT+CPIN?` 未读到回显（通道由 zte_ufi 独占/需专用协议），待后续确认。

## 14. 调试/电源管理线索（debugfs）

`/sys/kernel/debug`：`bdi clocks extfrag gpio ieee80211 memblock mmc0 mmc1 pmu_zx29 shrinker
suspend_stats suspend_time wakeup_sources zx29_gpio`；`pmu_zx29` 下有 `adc0 adc1 adc2 irq_cnt regs thread_cnt`；
`wakeup_sources` 有 `ufiwakelock`、`usbcfgmng_lock`、`mmi_get_power_lock`、`mmi_main_lock`、`mmc_work_wakelock0/1`、
`mmc0_detect`、`mmc1_detect`、`sd_detect_wakelock`、`keypad`、`dwc_otg_pm`、`uart_wakelock_1`、`zx234290-rtc`、`zx29-i2c0/1`、`zx234290`、`adc_lock`、`autosleep` 等。

## 15. 对主线移植的直接结论

| 模块 | 原厂做法 | 主线（Dösinger 树）现状 | 需要做的工作 |
|---|---|---|---|
| CPU/GIC/timer/UART/GPIO/watchdog/DMA | zx29 平台驱动 | ✅ 可用 | UZ901 DTS 节点（基址/IRQ/引脚见上） |
| SPI NOR（8MB，quad，ZD25LQ64A） | 私有 `spi-nor-dt` 平台驱动（0xf8a07000，IRQ 106，GPIO 93-98） | ❌ 不支持 NOR（树里只有 QSPI NAND） | 补 NOR 控制器/SPI MEM 模式驱动；分区表按 §1 |
| LED/按键 | leds-gpio（5 路）+ zx29_keypad_int | ✅ LED（gpio-leds）；按键驱动需确认 | DTS 写 5 路 gpio-leds；按键节点 |
| WiFi AIC8800DW（SDIO） | aic8800 RWNX（cfg80211） | ❌ 主线只到 D80/D80N station | 出树 aic8800 驱动移植（AP 模式 + DW + 32MB） |
| PMIC zx234290（I2C0 0x12） | MFD：gpadc/regulators/rtc | ❌ 不支持 | 新写 I2C MFD/regulator/rtc 驱动（SIM 供电、电池、RTC） |
| USB gadget | g_android：rndis,diag,adb,serial | ✅ CDC-ECM/ACM 可用 | configfs gadget 配 RNDIS+ACM；diag/adb 可裁 |
| LTE/基带 | cpko 静态链入内核 + ZSP 固件 | ⚠️ 仅基础 rproc/rpmsg；社区 ZSP IPC 已通 | 需 srsUE 派生用户态协议栈或 cpko shim（见 evaluation 第 6 节） |
| 存储布局 | imagefs(jffs2)+rootfs(squashfs)+userdata(jffs2) | 主线需 jffs2/squashfs/overlay | 分区按 §1；8MB 空间需裁剪 |
