# UZ901（ZX297520V3）刷机与救砖方法

> 适用：ZTE UZ901 V1.6（ZX297520V3 + ZD 25LQ64ATIG 8MB SPI NOR）
> 原则：**只刷 mtd4(rootfs)**，其余分区不动；刷前必须整片备份；永远不要在运行中的系统里擦写 rootfs。

---

## 0. 一键脚本 `scripts/zx_rescue.py`（推荐）

整个救砖流程（短接进入 BootROM → openloader 两段式 RAM 引导 → uboot_failsafe
RNDIS Web → 上传 / 擦除 / 写入 / 回读校验 / 重启）已封装成一个**单文件** Python 3
脚本，且**零第三方依赖**（串口直接调系统 API：Windows kernel32 / Linux·macOS termios，
不需要 `pip install pyserial`）。把 `scripts/zx_rescue.py` 单独发给别人也能直接用：
脚本内嵌了 `openloader` 与 `uboot_failsafe` 两个开源引导文件（SHA256 见 0.4），
不依赖仓库其它文件，离线也能跑。

> 更完整的使用文档（设备范围、桌面双击、菜单、命令行、FAQ）见
> [`zx-rescue-guide.md`](zx-rescue-guide.md)。

### 0.1 准备

- PC：Windows 10/11、Linux 或 macOS，**Python 3.8+（不需要安装任何 pip 包）**
- 驱动：Windows 10/11 自带 `usbser` 驱动，DL1 串口一般插上就能识别；老系统才需要装 ZTE USB 驱动
- 可选：`pip install pyusb` + libusb/WinUSB 驱动，配合 `--usb-bulk` 走原始 USB bulk 端点（一般用不到）
- 硬件：设备拆后盖，露出背面 `BOOT / TX / 1.8V / RXD` 调试焊盘（见 `img/Debug-Pins-Label.jpg`）
- 镜像：rootfs 刷机镜像 `rootfs_flash.bin`（3,244,032 B，squashfs + XZ `-Xbcj armthumb`）

### 0.1.1 桌面双击（Windows，推荐给不熟悉命令行的用户）

把仓库 `tools/desktop/` 里的两样东西一起复制到桌面：

```
桌面/
├── UZ901救砖.bat          # 双击它
└── UZ901救砖工具/
    ├── zx_rescue.py       # 主程序（与 scripts/zx_rescue.py 相同）
    └── 使用说明.txt
```

双击 `UZ901救砖.bat` 会打开中文菜单（自动探测 `py -3` / `python` / 常见安装目录 /
本机 Python，找不到时会提示 Python 下载地址）：

```
  1) 刷写 rootfs 镜像（最常用：修复系统 / 换定制系统）
  2) 刷写其它分区或整片恢复（高级，高风险）
  3) 只进入 Web Failsafe（可选自动 / 手动打开浏览器）
  4) 备份设备 flash
  5) 查看设备状态
  6) 离线自检
  0) 退出
```

选 1 → 把镜像文件拖进黑窗口（或输入路径）→ 输入大写 `YES` 确认，后面全自动。

### 0.2 最常用：刷 rootfs（救半砖 / 换定制系统）

```sh
python zx_rescue.py flash rootfs_flash.bin
```

脚本会：

1. 打印镜像大小 / md5 / sha256 与目标分区，要求输入 `YES` 确认（`--yes` 跳过）；
2. 检测 `http://192.168.72.1`：已在线则直接继续；否则打印短接说明并一直等待设备进入下载模式；
3. 自动识别 DL1 串口 → 发 Joselito 漏洞（CVE-2026-40003）绕过 secure boot →
   下载 `openloader` 到 SRAM `0x00082000` → 下载 `uboot_failsafe` 到 DDR `0x21DF0000`；
4. 等 RNDIS + Web Failsafe 上线；
5. 读取设备 `/get_flash_info` 与 `/get_partitions`，按**设备报告**的闪存容量和分区大小校验镜像
   （UZ901 的 8MB 布局只用于本地提示，不匹配会在擦写前中止）；
6. 上传镜像到设备内存（校验长度；设备回显的摘要不可靠时以回读校验为准）→ 分段擦除 → 分段写入；
7. 通过 `/backup?part=rootfs` 回读，与镜像逐字节比对（`--no-verify` 可跳过）；
8. 发送 `/reboot`，提示拔掉 USB 再插上冷启动。

刷 rootfs 只影响 mtd4；userdata / imagefs / uboot / nvrofs / zloader 都不会动。

### 0.3 其他用法

| 命令 | 作用 |
|---|---|
| `python zx_rescue.py` / `python zx_rescue.py menu` | 交互式菜单（桌面双击走这里） |
| `python zx_rescue.py flash rootfs_flash.bin` | 刷 rootfs（默认目标），全自动 |
| `python zx_rescue.py flash full_8M.bin --part full --yes` | 整片恢复（必须等于设备报告的闪存容量，UZ901 为 8,388,608 字节，高危） |
| `python zx_rescue.py flash imagefs.bin --part imagefs` | 刷 imagefs（内核 + 基带固件） |
| `python zx_rescue.py flash uboot.bin --part uboot --yes` | 刷 uboot（高危） |
| `python zx_rescue.py backup full -o backup_8M.bin` | 整片备份（经 failsafe `/backup` 接口） |
| `python zx_rescue.py backup rootfs -o rootfs_backup.bin` | 只备份 rootfs |
| `python zx_rescue.py ramboot --browser` | 只引导进 Web Failsafe，上线后**自动**用默认浏览器打开界面 |
| `python zx_rescue.py ramboot --no-browser` | 只引导进 Web Failsafe，只打印地址，**手动**用浏览器打开（默认） |
| `python zx_rescue.py status` | 查看 failsafe 是否在线、闪存型号/容量、分区表、bootargs、memtest |
| `python zx_rescue.py self-test` | 离线自检（校验内嵌引导文件 + 本地模拟 HTTP 刷写流程，不需要硬件） |

常用选项：

- `--no-ramboot`：设备已在 Web Failsafe（例如上次只做到一半），跳过短接 / RAM 引导；
- `--port COM22` / `--port /dev/ttyACM0`：手动指定下载串口（默认自动找 DL1）；
- `--backup-before backup_8M.bin`：刷写前先自动整片备份（刷高风险目标时建议加）；
- `--no-verify` / `--strict-verify`：关闭回读校验 / 校验失败直接报错退出；
- `--stage1 FILE --stage2 FILE`：替换内嵌的引导文件；
- `--no-exploit`：禁用 secure boot 绕过（仅调试用，正常设备必须启用）；
- `--wait 0`：一直等待设备进入下载模式（默认等 1800 秒）；
- `--web-url URL`：改 Web Failsafe 地址（默认 `http://192.168.72.1`）。

### 0.4 内嵌引导文件

| 文件 | 大小 | SHA256 | 来源 |
|---|---|---|---|
| `openloader_up_hdr.bin` | 4,384 B | `c7a9f19a00f2a664c47ce85f6ace049b7ff48430c89fc7e1017f244ba4a1b787` | zx297520v3-mainline/openloader（带 0x1B8 引导头，entry `0x000821B9`） |
| `uboot_failsafe.bin` | 301,480 B | `705b15870758c125f4e64cbc5bfe9e86ba2f7309fde6be35312d62c5c979b530` | WifiChan/7520v3-u-boot（Web Failsafe U-Boot） |

脚本每次运行都会校验解压后的 SHA256；`self-test` 还会用本地 mock HTTP 服务器把
上传 / 擦除 / 写入 / 回读 / 重启完整跑一遍。

### 0.5 常见问题

- **脚本一直等设备 / 找不到 DL1 串口**：确认短接的是 `BOOT` 与 `1.8V`（不是 TX/RXD），
  保持短接再插 USB 上电；Windows 设备管理器应出现 `DL1 Interface (COMx)`，没有就先装
  `ZTE_USB_Drivers` 或换 USB 口/线；脚本超时时会列出当前串口，可用 `--port COM22` 手动指定。
  Linux 把用户加入 `dialout` 组，或用 `--port /dev/ttyACM0`。
- **提示 `无法连接 http://192.168.72.1`**：设备还没进 failsafe，或电脑没拿到
  `192.168.72.x` 地址（RNDIS 网卡没驱动 / 被禁用）。可先 `ramboot` 再 `status` 排查。
- **`ramboot` 成功但 Web 打不开**：等 10~20 秒让 RNDIS/DHCP 就绪；检查是否有别的网卡
  占用了 `192.168.72.x` 网段；或加 `--browser` 让脚本自动开浏览器。
- **上传后提示“设备回报的摘要与本地 MD5 不一致”**：部分 uboot_failsafe 的 `/upload`
  回显摘要不是真实 MD5（固件里 hex 表被改过），脚本已改为只按长度确认上传，并依赖
  写入后的**回读逐字节校验**判断是否刷写成功；不是错误。
- **刷完设备没反应**：软重启后 USB 不会立即重新枚举，**拔掉 USB 再插上**冷启动，等 30~60 秒。
- **回读校验失败**：先用 `status` 看设备分区表 / 闪存是否正常；可重刷一次；仍失败时用
  `backup full` 把整片读出来人工比对。
- **双击 bat 提示没有 Python**：装 Python 3.8+（勾选 Add python.exe to PATH）即可，
  不需要装任何其它包。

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

> 以上 3.1~3.3 的手工流程已全部封装进 `scripts/zx_rescue.py`（推荐直接
> `python zx_rescue.py flash rootfs_flash.bin`）；下面保留原理与手工步骤供理解/排障。

本仓库 `scripts/flash_failsafe.py` 是最早的刷写脚本（只做 3.3 这一段，不含 RAM 引导与回读校验）：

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
- 修复：直接运行 `python zx_rescue.py flash rootfs_flash.bin`（等价于 BootROM 短接 → ramboot → uboot_failsafe → 刷回 rootfs + 回读校验），或按第 3 节手工操作。imagefs/userdata/nvrofs 未动，数据都在。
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

---

## 8. 当前 imagefs 的 bypass 状态与内核切换（2026-12-31）

**现状**：设备 imagefs 已不是原厂内核分块，而是路线 2 的 bypass 包：
- `cpuap_00.lzma`（428B，stage-1：写 `guiEfuseStatus=1` 跳过 `secure_verify` + stub 调 stock loader 加载 `kern_*` + `setenv bootargs`）；
- `kern_00..19.lzma`（自编 dbg32 内核，`CONFIG_ARM_THUMB=y`）；
- 其余 `cpuphy_*.lzma`/`evb_cpurpm.img`/`nvr*`/`fotaflag` 未动。
- 本地对应：`fw/work/ramboot/bypass/`（dbg32）、`bypass_dbg31/`（dbg31）、`imagefs_backup/`（原厂 23 块 `cpuap_00..22.lzma`，2,991,239B）、`imagefs_backup_orig.bin`（原厂 imagefs 整分区 4,325,376B）。

### 8.1 切回原厂内核（恢复 4G/AT/LED，无需短接）

1. 设备 SSH 可连（当前 dbg32 下 22 端口稳定）。
2. `mount -o remount,rw /mnt/imagefs`；删除 `/mnt/imagefs/cpuap_*.lzma` 与 `/mnt/imagefs/kern_*.lzma`（jffs2 余量：删后约 3,097KB ≥ 原厂 2,991KB）；上传 `imagefs_backup/cpuap_00..22.lzma`（21 个 kern 块 ~1.9MB，逐文件 `cat >` 或 SFTP 均可，完成后 `md5sum` 校验）；`sync`。
3. 冷启动（拔插 USB）→ stock U-Boot 用原厂签名内核正常启动（`secure_verify` 通过）。
4. 原厂内核启动时做 `verify_app` 三文件校验（`/bin/busybox`、`/etc/rc`、`/sbin/zte_ufi` 的 SHA256 必须与厂商一致，否则 ~29s 复位）。当前定制 rootfs 三文件与 `fw/rootfs/` 一致（md5 相同），实测可通过；以后改 rootfs 务必保持这三文件不变。
5. 若 SSH 不可用或写坏：短接 `BOOT+1.8V` 进 DL → `python scripts/zx_rescue.py flash fw/work/ramboot/imagefs_backup_orig.bin --part imagefs --yes`（整分区恢复原厂 imagefs）。

**执行记录（2026-12-31 12:45–12:48，已完成）**：`scripts/kernel/switch_stock.py` 上传 23 块原厂 `cpuap_00..22.lzma`（2,991,239B，设备端 md5 23/23 通过）→ `reboot` 后冷启动进入原厂内核：`uname` = `3.4.110-rt140 #2 PREEMPT RT Fri Mar 28 07:42:52 Asia 2025`；`/sys/class/leds` 5 路恢复（wifi_led/modem_g_led/modem_r_led/sim_hotswap/sim_switch_a_ctrl）；`zte_ufi`/`goahead`/`hostapd`/`udhcpd`/`dnsmasq`/`dropbear` 均在，`/dev/at_ps`/`/dev/cpnv`/`/dev/rpm0` 在；`uz901 status` 基带为 `Limited Service/无信号/数据未连接`（与 `docs/uz901-toolbox.md` 早先原厂基线快照一致，非回归）。同批在原厂内核下采集的 UZ901 硬件档案见 `docs/uz901-hardware-dossier.md`（脚本 `scripts/kernel/collect_hw.py` + `verify_stock.py`）。

> 备注：切回前过夜监测 `mon_overnight.py` 在 11:50–12:14 前 8 次采样正常（uptime 2329→3231s，MemFree ~4164 kB，dropbear PID 827 稳定），12:14:40 起设备从 USB 消失（非看门狗重启，重新上电后 uptime 归零）；原因未定位，dbg32 长稳留待后续复查。

### 8.2 再切回自编内核（实验用）

同上反向：删原厂 `cpuap_*.lzma` → 上传 `bypass/cpuap_00.lzma` 与 `kern_00..19.lzma` → `sync` → 冷启动。两套块不能同时在 imagefs（4.2MB 装不下 2.99+1.9MB），同一时刻只能一套。

### 8.3 自编内核（dbg32）相对原厂的已知缺失

`cpko`（4G/AT/语音/NV/PS 休眠）、UFI LED 驱动（`/sys/class/leds` 缺失，`uz901 led/status` 的 LED 栏为空）、`verify_app`、`ddrnet`、`zx234290-regulator`；WiFi/USB gadget/Web/8080/SSH/zram/工具页正常。
