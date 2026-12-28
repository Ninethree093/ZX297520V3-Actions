# Step 0：从 imagefs 还原内核与配置推断

> 结论先行：内核可从 `imagefs` 无损还原（uImage + 原始 ARM Image，CRC 全部校验通过）；
> **内核没有内嵌 `.config`（IKCONFIG 未开）、没有 KALLSYMS、没有 CONFIG_MODULES**，全部驱动内建；
> 但 `zram`、`swap` 核心、`sch_htb/sch_sfq/cls_u32`、6 个 cpufreq governor、LED 触发器都已编入，
> 因此所有增强都可以在用户态完成，不需要动内核。

---

## 1. 还原过程

设备 `/mnt/imagefs`（jffs2，只读挂载）中存放内核与基带固件的分块：

| 文件 | 数量 | 单块解压后 | 说明 |
|---|---|---|---|
| `cpuap_00.lzma` … `cpuap_22.lzma` | 23 块 | 前 22 块各 262,144 B，最后一块 21,620 B | AP 侧内核镜像分块，LZMA_ALONE（`5d 00 00 08 00 …`） |
| `cpuphy_00..08.lzma` | 9 块 | — | 基带/PHY 固件 |
| `evb_cpurpm.img` | 1 | 32,668 B | RPM 固件 |
| `nvrwall.bin` / `nvrwoall.bin` / `nvrwall.hash` / `fotaflag` | | | nv 表与 FOTA 标记（`fotaflag` 为 1024 字节全 `0xFF`） |

把 23 块 `cpuap_*.lzma` 依次 `lzma.decompress` 后拼接，得到 **5,788,788 字节**，结构如下：

```
偏移 0x000000  ┌──────────────────────────────────────────────┐
               │ 384 字节 0x00 填充                            │
偏移 0x000180  ├──────────────────────────────────────────────┤
               │ uImage 头 (64B)                              │
偏移 0x0001C0  ├──────────────────────────────────────────────┤
               │ 原始 ARM Image 5,788,340 字节 (未压缩)        │
偏移 0x0585344 └──────────────────────────────────────────────┘
```

uImage 头解析（大端，64 字节）：

| 字段 | 值 |
|---|---|
| magic | `0x27051956` ✔ |
| hcrc | `0xa493159e` ✔（头部 CRC32 通过） |
| time | 0 |
| size | 5,788,340 |
| load / ep | `0x20448000` / `0x20448000` |
| dcrc | `0xb26c6c03` ✔（载荷 CRC32 通过） |
| os / arch / type / comp | 5 (Linux) / 2 (ARM) / 2 (Kernel) / 0 (none) |
| name | `Linux-3.4.110-rt140` |

载荷（`vmlinux.bin`）是**未压缩的 ARM Image**（`type=2, comp=0`），所以可以直接做字符串与结构分析：

| 文件 | 大小 | MD5 | SHA256 |
|---|---|---|---|
| `cpuap_all.bin`（23 块拼接） | 5,788,788 | `ba2cde71da3316d42b14d79043918d12` | `a5346f23487b90344da8d383ff734b56fdbc6a29bf21a7544643190c4ca49526` |
| `vmlinux.bin`（去掉 384B 填充 + 64B 头） | 5,788,340 | `5e3feb588af39e3d66596a9c5f4abca1` | `55ce1fdde13f739ff833fb825e723671f8bb6a6c8b74efb27e87e359eb6dea81` |

> 附带发现：之前本地保存的 `work/kernel.bin` 与 `cpuap_all.bin` 逐字节相同（MD5 一致），说明它就是这份内核的副本。

---

## 2. 配置能否恢复？

**不能精确恢复，只能推断。** 依据：

- 搜索 `IKCFG_ST` / `IKCFG_ED`：**不存在**（`CONFIG_IKCONFIG` 未开）；
- 搜索 gzip 魔数 `1f 8b 08`：**不存在**（没有压缩的 config 段）；
- 设备上 `/proc/config.gz` 不存在；
- `/proc/kallsyms` 不存在/为空，内核里也没有 `kallsyms` 相关字符串（`CONFIG_KALLSYMS` 未开，无法从压缩符号表反推函数清单）。

### 2.1 编译信息（字符串直接可见）

```
%s version %s (SCM@ZTE) (gcc version 4.9.4 (Buildroot 2015.08.1-svn2614) ) %s
3.4.110-rt140
```

与 `uname -a`：`Linux UZ901 3.4.110-rt140 #2 PREEMPT RT ...` 一致。源码树 `zx297520v3-mainline/linux-3.4`（Makefile 3.4.110 + `localversion-rt=-rt140`）与本机内核同源。

### 2.2 模块加载能力：**没有**

| 检查项 | 结果 |
|---|---|
| 字符串 `vermagic` / `module_layout` / `init_module` / `delete_module` / `insmod` | 全部 **0 次**（`Unknown symbol` 仅出现在 ARM unwind 报错里） |
| `/proc/modules` | 空 |
| `/lib/modules` | 不存在（原厂 `/etc/rc` 里的 `insmod … .ko` 分支全部因文件不存在被跳过） |
| `/sys/module` | 36 个条目，全部是内建驱动/子系统的 module 实例（见下） |

`/sys/module` 列表（内建）：

```
8021q aic8818_fdrv block brd bridge cfg80211 cpuidle dwc_otg fast_common g_android ipv6
kernel lanip_filter_ipv4 loop mac80211 mmc_core mmcblk mnl_netlink net_ext_modul
nf_conntrack nf_conntrack_ipv4 nf_conntrack_tftp nf_defrag_ipv6 ppp_mppe printk reset
rfkill rpmsg_sim sch_htb spurious tcp_cubic ubi xz_dec zx234290 zx_at zx_cpuidle zx_suspend
```

> 注意 `ubi` 模块存在（虽然 rootfs/imagefs 用的是 squashfs/jffs2）；`zx_at` 是基带 AT 通道驱动；`lanip_filter_ipv4`、`fast_common` 是 ZTE 的快速转发/局域网过滤模块。

### 2.3 按证据推断的关键配置项

| 子系统 | 推断 | 证据 |
|---|---|---|
| CPU/架构 | ARMv7-A 单核（UP），PREEMPT_RT；实测 MIDR `0x410fd034` = Cortex-A53 r0p4（AArch32，无 VFP/NEON） | `kernel/up.c`、`kernel/rcutiny.c`、`kernel/rtmutex.c`、`kernel/sched/rt.c`、cmdline `console=ttyS1` |
| 模块 | `CONFIG_MODULES=n` | 2.2 节 |
| 调试 | `DEBUG_FS=y`（已挂载 `/sys/kernel/debug`）；`KALLSYMS=n`；`IKCONFIG=n` | 设备 `/proc/mounts`；字符串 |
| 文件系统 | `squashfs`、`jffs2`、`tmpfs`、`ramfs`、`devpts`、`proc`、`sysfs`、`debugfs`、`inotify`；**无** ext4/vfat/fuse/nfs/cifs/iso9660/overlayfs/ubifs/yaffs | `/proc/filesystems`；`fs/jffs2/*`、`fs/notify/inotify/*` 路径字符串；`ext4_int` 仅是符号名片段 |
| 交换 | `swap` 核心 + `zram`（zram0 默认 12MB） | `swapon: swapfile has holes`、`Adding %uk swap on %s`、`zram: Invalid value for num_devices`、`/dev/zram0`、`/sys/block/zram0` |
| 调频/待机 | `cpufreq`（驱动 `zx_cpufreq`，312/624MHz）、`cpuidle`、`suspend`；governor：interactive/conservative/userspace/powersave/ondemand/performance | `/sys/devices/system/cpu/cpu0/cpufreq/*`；`drivers/cpufreq/cpufreq_interactive.c`、`drivers/soc/zte/power/zx29-cpufreq.c`、`zx29-pm.c` |
| 网络调度 | `sch_htb`、`sch_cbq`、`sch_hfsc`、`sch_sfq`、`cls_u32` | `net/sched/sch_htb.c`、`sch_cbq.c`、`sch_hfsc.c` 字符串；实测 `tc qdisc add … htb`、`sfq`、`u32 filter` 全部成功 |
| Netfilter | `ip_tables`（filter/nat）、`ip6_tables`、`nf_conntrack`、`nf_nat`、xt matches：string/state/mac/limit/conntrack/mark/icmp/webstr/tcpmss/policy/length/iprange/tos/dscp/udplite/udp/tcp；targets：CLASSIFY/MARK/REJECT/REDIRECT/NETMAP/MASQUERADE/DNAT/SNAT/ERROR/TCPMSS/TTL/TOS/DSCP；**无** TPROXY/statistic/hashlimit/owner/time/comment | `iptables -m/-j` 实测；`net/ipv4/netfilter/*` 字符串 |
| 桥/VLAN/隧道 | `bridge`、`8021q`、`tun`、`ppp`/`ppp_mppe`/`pppoe` | `/sys/module/bridge`、`8021q`、`ppp_mppe`；`drivers/net/tun.c`；`/dev/tun` |
| 无线 | `cfg80211`、`mac80211`、`aic8800`（RWNX，SDIO） | `drivers/net/wireless/aic8800/rwnx_*.c`、`ipc_host.c`；`/sys/module/aic8818_fdrv`；`phy0` |
| USB | `dwc_otg`、`g_android`（f_adb、f_mass_storage、f_mbim、u_diag、u_ether/u_serial 等） | `drivers/usb/gadget/*` 路径；`/sys/class/android_usb/android0`；UDC `zx29_hsotg.0` |
| 存储/外设 | `mmc_core` + `zx29_mmc`（SDIO WiFi 用 mmc0，mmc1 无卡）、SPI NOR（`zxic_spifc`）、I2C、RTC `zx234290`、watchdog、keypad input | `drivers/mmc/host/zx29_mmc.c`、`zx29_mmc` 线程；`/proc/iomem`；`event0` |
| 基带 | `zx_at`（`/dev/at_ps`）、`rpmsg_sim`、`cpnv`、`rpm0/rpm1`、`efuse` | `/sys/module/zx_at`、`rpmsg_sim`、`/dev/at_ps`、`/dev/cpnv`、`/dev/rpm0` |

### 2.4 与公开 defconfig 的差异

`linux-3.4/arch/arm/configs/` 里只有 `zx297510*`（297510 板型，6 个）和 `ap4evb`，**没有 297520v3 / 8M NOR 的 defconfig**。最接近的 `zx297510ufi_defconfig` 与本机内核差异巨大：

| 选项 | zx297510ufi_defconfig | 本机实测 |
|---|---|---|
| `CONFIG_MODULES` | `y`（+ MODVERSIONS） | **n** |
| `CONFIG_IKCONFIG` | `y` | **n** |
| `CONFIG_KALLSYMS` | `y` | **n** |
| `CONFIG_DEBUG_INFO` | `y` | 无（镜像 5.8MB，未带调试信息） |
| `CONFIG_IP_NF_IPTABLES` / `NF_CONNTRACK` | **not set** | 已启用（含大量 xt 模块） |
| `CONFIG_PPP` / `CONFIG_NFS_FS` | not set / not set | ppp 已启用；NFS 无 |
| `CONFIG_MAC80211` / `CFG80211` | not set | 已启用（AIC8800） |
| `CONFIG_FUSE_FS` / `EXT4_FS` | not set | 无 |
| 显示/音频（FB、sound/soc/sanechips） | 启用 | 无对应硬件，内核中未编入（`drivers/video`、`sound/` 路径字符串缺失） |
| 平台 | 297510 EVB | 297520v3 UFI（8M NOR） |

→ 想靠 defconfig 直接复现本机内核配置不现实；P2 自编内核需要“重建配置 + 自行验证全部外设”，见 `p2-kernel-evaluation.md`。

---

## 3. 对后续步骤的结论

1. **不能通过 `.ko` 扩展内核**（MODULES=n），所有增强只能走用户态（本项目 Step 1/2 的做法）或整体替换内核（P2）。
2. `zram` 与 `swap` 核心已内建：原厂 `/etc/rc` 本来就写了 `mkswap /dev/zram0; swapon /dev/zram0`，只是 busybox 没编 `swapon` applet → 补一个 21KB 的 `/sbin/swapon` 就真正生效（Step 2）。
3. `sch_htb` + `sch_sfq` + `cls_u32` 已内建，原厂自带 `/sbin/tc_tbf.sh`（基于 `nv get tc_enable/tc_downlink/tc_uplink`）可直接复用做限速（Step 1）。
4. 内核是**未压缩 ARM Image + 标准 uImage 头**，如果将来 P2 要自编内核，打包格式明确（`load/ep=0x20448000`，uImage CRC 可用脚本重算）。
