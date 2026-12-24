# UZ901（ZX297520V3）刷机与救砖方法

> 适用：ZTE UZ901 V1.6（ZX297520V3 + ZD 25LQ64ATIG 8MB SPI NOR）
> 原则：**只刷 mtd4(rootfs)**，其余分区不动；刷前必须整片备份；永远不要在运行中的系统里擦写 rootfs。

---

## 1. 分区表（8MB SPI NOR）

| 分区 | mtd | 起始偏移 | 大小 | 说明 |
|---|---|---|---|---|
| zloader | mtd0 | `0x000000` | 32 KB | 一级引导 |
| nvrofs | mtd1 | `0x008000` | 224 KB | 只读 nv 配置 |
| uboot | mtd2 | `0x040000` | 160 KB | U-Boot |
| imagefs | mtd3 | `0x068000` | 4224 KB (4.125MB) | jffs2，内核 `cpuap_*.lzma` + 基带固件 `cpuphy_*.lzma`、`evb_cpurpm.img`、nv 表等（已用 98%，余约 64KB） |
| rootfs | mtd4 | `0x488000` | 3168 KB (3,244,032 B) | squashfs4 + XZ（`-Xbcj armthumb`），只读 |
| userdata | mtd5 | `0x7A0000` | 384 KB | jffs2，挂载为 `/mnt/userdata`，`/etc_rw -> /mnt/userdata/etc_rw` |
| 合计 | | | 8,388,608 B | `0x800000` |

内核命令行（`/proc/cmdline`）：

```
root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600 no_console_suspend
mtdparts=spi-nor-dt:32k@0x0(zloader),224k@0x8000(nvrofs),160k@0x40000(uboot),
4224k@0x68000(imagefs),3168k@0x488000(rootfs),384k@0x7a0000(userdata) boot_reason=0 system=normal
```

---

## 2. 刷机前必做：整片备份

用编程器（CH341A + SOP8 夹子，或拆焊芯片到转接座）读出整片 8MB，保存为 `full_flash_8M.bin`，并计算 SHA256 留底。

- 芯片：**ZD 25LQ64ATIG**（SOP-8，左下角圆点为 1 脚；在屏蔽罩下面）
- 编程器软件：NeoProgrammer（芯片型号选 `ZD25LQ64A` 或兼容的 `W25Q64BV/JV`，**3.3V**）
- 设备必须彻底断电（拔 USB、断电池），否则在线夹读写出错
- 建议同时把 `full_flash_8M.bin` 分段核对各分区（`dd`/Python 切片对比 mtd0–mtd5）

> 如果已经无法开机、也没有备份：先用编程器读出整片（哪怕是坏的）留底，再按第 7 节恢复。

---

## 3. 刷机路线总览（不需要拆焊，可反复刷）

```
PC ──USB── UZ901
 ① 断电，短接背面 BOOT + 1.8V 焊盘，插 USB 上电 → 进入 BootROM 下载模式（DL1/DL2 端口）
 ② PC 运行 ramboot 脚本（CVE-2026-40003 bypass）：
      BootROM ← openloader_up_hdr.bin（SRAM）
      openloader ← uboot_failsafe.bin（DDR 0x21DF0000）
 ③ uboot_failsafe 启动后设备变成 USB RNDIS 网卡，PC 侧固定 192.168.72.1
 ④ flash_failsafe.py 通过 http://192.168.72.1 上传 rootfs → erase → write → reboot
 ⑤ 软重启后 USB 不会立即枚举：拔掉 USB 再插上（冷启动），等 30~60 秒
```

### 3.1 进入下载模式（短接）

1. 拆后盖，找到主板背面 4 个调试焊盘：`BOOT / TX / 1.8V / RXD`。
2. **拔掉 USB、断电池**。
3. 用镊子/短导线把 **BOOT** 与 **1.8V** 焊盘短接并保持。
4. 保持短接插入 USB 上电；Windows 设备管理器“端口”出现 `DL1 Interface (COMx)` / `DL2 Interface (COMx)`。
5. 松开短接（之后由 ramboot 脚本接管）。
   > 若几秒内没开始下载，设备会跳回正常启动，需重新断电再短接。

### 3.2 ramboot：载入 openloader + uboot_failsafe

文件：

| 文件 | 来源 | 大小 |
|---|---|---|
| `openloader_up_hdr.bin` | zx297520v3-mainline / openloader（带头的 openloader） | 4,384 B |
| `uboot_failsafe.bin` | [WifiChan/7520v3-u-boot](https://github.com/WifiChan/7520v3-u-boot) 的 failsafe U-Boot | 301,480 B |

ramboot 脚本为社区实现的 ZX297520V3 USB 下载工具（Python + pyserial/pyusb，两段式 RAM boot，`-e` 开启 secure boot bypass），典型用法：

```sh
python3 zx_ramboot.py -e --serial \
    -1 openloader_up_hdr.bin \
    -2 uboot_failsafe.bin \
    --ddr 0x21DF0000
```

- 脚本会**一直等待**设备进入下载模式（建议后台运行，30 分钟内短接都有效）。
- 成功后设备重启进入 uboot_failsafe，USB 复合设备切换为 RNDIS（PC 端看到新网卡，IP `192.168.72.1`）。
- 依赖：`pip install pyserial pyusb`；Windows 下 `--serial` 走 CDC 串口（保留 RNDIS 驱动，无需 libusb/WinUSB）。

### 3.3 通过 uboot_failsafe 写入 rootfs

failsafe U-Boot 自带 HTTP 服务（`http://192.168.72.1`）：

| 接口 | 作用 |
|---|---|
| `GET /` | 探活（failsafe 页面） |
| `POST /upload` | multipart 上传镜像到内存（字段名 `rootfs`） |
| `GET /flash_step?mode=erase&offset=N` | 分段擦除 mtd4（返回已处理进度 `written`） |
| `GET /flash_step?mode=write&offset=N` | 分段写入 mtd4 |
| `GET /reboot` | 重启 |

本仓库 `scripts/flash_failsafe.py` 已封装完整流程：

```sh
python3 scripts/flash_failsafe.py out/rootfs_flash.bin
# 输出 image=... size=3244032 md5=... → upload → erase → write → reboot → DONE_FLASH
```

- 脚本默认连接 `http://192.168.72.1`，会等待最多 240 秒直到 failsafe Web 可达；
- 上传后校验返回的长度与镜像一致；再分步 erase / write 直到 `done=1`；
- 最后调用 `/reboot`（设备断开是正常现象）。

### 3.4 刷完冷启动

软重启后 USB 不会立即重新枚举，**拔掉 USB 再插上**即可冷启动。等待 30~60 秒：

- Windows 出现 `USB\VID_19D2&PID_0581` 复合设备与 RNDIS 网卡（PC 侧 `192.168.100.100`）
- 浏览器打开 `http://192.168.100.1/` 是新版单页后台
- SSH `admin@192.168.100.1` 密码 `12345678`
- `uz901 status` 正常输出；`/proc/swaps` 出现 `/dev/zram0`（zram swap 生效）

---

## 4. 镜像要求与校验

### 4.1 rootfs 镜像格式

- squashfs 4.0，XZ 压缩，**必须加 `-Xbcj armthumb`**（与内核 squashfs 解码器/xz_dec 匹配）：
  ```
  mksquashfs rootfs out.bin -noappend -comp xz -b 262144 -Xbcj armthumb \
      -all-root -no-xattrs -always-use-fragments -pf pseudo.txt -no-progress
  ```
- 之后**补零到 3,244,032 字节**（rootfs 分区大小），得到可刷写的 `rootfs_flash.bin`。
- 本仓库 `scripts/make_image.sh` 已包含以上步骤。

### 4.2 内核 `verify_app` 三文件校验（极其重要）

内核启动时会校验以下三个文件的 SHA256，**任一不匹配，约 29 秒后自动复位**（表现为反复重启）：

| 文件 | SHA256（厂商原版） |
|---|---|
| `/bin/busybox` | `ff3eb7874cd6cdf9c1db9c26b8f77ea9cbc8cfb80c10b98822a975a8d1dfd2a9` |
| `/etc/rc` | `763bf7177f065e911bc06ce5d97004ff8d58671d49ee11993896558950e4e8e6` |
| `/sbin/zte_ufi` | `4632918ca3fb904c63bcaae1c83d8da6430e05542a772f145d5a4757c0825c1e` |

- 自定义启动逻辑**不能改 `/etc/rc`**，要挂在 `/etc/inittab` 的 respawn 项（`/usr/sbin/wb-boot.sh`）里；
- 替换 busybox 或 zte_ufi 会导致校验失败（本项目没有替换它们）。

### 4.3 刷后自检清单

```sh
cat /proc/cmdline                 # 确认 root=/dev/mtdblock4
cat /proc/swaps                   # /dev/zram0 应已启用（~12284K）
uz901 status                      # 状态总览
uz901 perf / led / qos / dns / swap
df -k / /mnt/userdata             # rootfs 只读、userdata 余量
dmesg | head                      # 或 cat /proc/version
```

---

## 5. 救砖指南（按损坏程度）

### 5.1 只坏了 rootfs（最常见：反复重启 / 卡在内核挂载 rootfs / 白灯常亮但 USB 有 DL 口）

- 现象：串口日志 `VFS: Unable to mount root fs on unknown-block(31,4)` → `Kernel panic`；或刷错镜像导致 verify_app 复位。
- 修复：按第 3 节重新走 **BootROM 短接 → ramboot → uboot_failsafe → 刷回正确 rootfs**。imagefs/userdata/nvrofs 未动，数据都在。
- 想回原厂：把 `rootfs_flash.bin` 换成原厂 mtd4 备份（或整片备份的 `0x488000` 起 3,244,032 字节）刷入。

### 5.2 连 BootROM 下载口都没有（短接无 DL 端口）

- BootROM 在芯片内部，理论上短接 BOOT+1.8V 总能进 DL 模式；如果进不去，检查焊盘/短接是否牢靠、USB 线、驱动（`ZXIC_Develop_Driver`）。
- 仍不行 → 走编程器路线（第 6 节）。

### 5.3 uboot / zloader / nvrofs / imagefs 被破坏（整片砖）

- 只能用编程器整片写回 `full_flash_8M.bin`（8,388,608 字节，SHA256 与备份一致）。
- 若没有备份：找同型号 UZ901 V1.6 的整片备份（注意固件版本差异），或用编程器先读出坏片留底再尝试。

### 5.4 刷完第一次启动后 USB 不枚举

- 这是软重启后的正常现象：**拔掉 USB 再插上**冷启动。

### 5.5 反复重启（约 29 秒一次）

- 99% 是 verify_app 三文件哈希不匹配：用 `unsquashfs` 检查镜像里的 `/bin/busybox`、`/etc/rc`、`/sbin/zte_ufi` 是否被改动；对照 4.2 节哈希。
- 其次检查 squashfs 是否漏了 `-Xbcj armthumb` 或没补零到 3,244,032 字节。

### 5.6 开机后无 WiFi / 无 4G

- 确认没动过 imagefs（内核 + 基带固件）与 nvrofs；
- `ls /mnt/imagefs` 应有 `cpuap_00..22.lzma`、`cpuphy_00..08.lzma`、`evb_cpurpm.img`；
- 检查 `/etc_rw/wifi/hostapd.conf`、`/etc_rw/udhcpd.conf` 是否被破坏（在 userdata，可删掉让系统重建）。

---

## 6. 编程器离线恢复（最终手段）

1. 完全断电，拆机，取下屏蔽罩，找到 ZD 25LQ64ATIG（SOP-8）。
2. CH341A（3.3V）+ SOP8 夹子，或拆焊到转接座。
3. NeoProgrammer 选 `ZD25LQ64A`（或 W25Q64 兼容），先读出当前片内容留底。
4. 打开 `full_flash_8M.bin`（必须 8,388,608 字节）→ Erase → Blank check → Program → Verify。
5. 再读出整片与备份做 SHA256 比对，一致后装回。
6. 上电验证：RNDIS 网卡 + `http://192.168.100.1/` 登录页。

> 原厂登录：`admin` / `i-need-debug`（恢复原厂整片备份后）。本定制 rootfs 登录：`admin` / `12345678`。

---

## 7. 注意事项

- **绝对不要**在运行中的系统里对 rootfs（mtd4）做擦写：页缓存/代码都在被擦的分区上，会直接半砖。
- 刷 rootfs **不会**清除 userdata（`/etc_rw` 里的设置、短信库 `sms.db`、nv 配置都在 userdata）。
- 刷 rootfs 也**不会**动 imagefs（内核/基带）与 uboot/zloader。
- 短接时只碰 `BOOT` 与 `1.8V` 两个焊盘，别短到旁边元件；UART 是 1.8V TTL，不能用 5V 串口直连。
- 操作前把 `full_flash_8M.bin` 多存几份（本地 + 网盘）。
