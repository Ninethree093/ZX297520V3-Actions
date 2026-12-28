# `zx_rescue.py` 使用文档（一键救砖 / 刷机）

> 版本：v1.1.0 ｜ 单文件 `scripts/zx_rescue.py` ｜ 桌面双击入口 `tools/desktop/`
>
> 它做什么：把「短接 BOOT+1.8V → BootROM 下载 → openloader 两段式 RAM 引导 →
> uboot_failsafe Web 界面 → 上传 / 擦除 / 写入 / 回读校验 / 重启」整套流程做成
> 一个**双击就能跑**的脚本；**不需要 `pip install` 任何东西**（只要系统里有 Python 3.8+）。

---

## 1. 适用设备范围（先看这一节）

| 项目 | 说明 |
|---|---|
| **已实测设备** | ZTE **UZ901** 随身 WiFi，主板 **V1.6**，SoC **ZX297520V3**（Cortex-A53 r0p4，`MIDR=0x410fd034`，跑在 AArch32 / ARMv7 软浮点，无 VFP/NEON），**8MB SPI NOR**（JEDEC `0x5E5017`，`spi-nor-dt` 识别为 HS25LQ64A；资料常写作 ZD25LQ64A），32MB RAM，6 个分区（zloader / nvrofs / uboot / imagefs / rootfs / userdata） |
| **兼容范围** | 其它 **ZX297520V3 + SPI NOR** 的 ZTE 设备（如 MF920U 等同平台机型），只要：① BootROM 下载协议一致（SYNC `0x5A`/ACK `0xA5`，DOWNLOAD `0x7A`，RUN `0x8A`，WRITE32 `0x6A`）；② 允许用 CVE-2026-40003 绕过 secure boot 后从 SRAM 引导 openloader；③ 能跑内嵌的 `uboot_failsafe`（RNDIS + Web） |
| **如何适配其它机型** | 连上设备后，脚本会读取 `/get_flash_info`（闪存型号与容量）和 `/get_partitions`（各分区 offset / size），**以设备报告为准**校验镜像大小与分区是否存在；UZ901 的 8MB 分区表只用于本地预检和提示，不写死 |
| **不适用** | ❌ ZX297520V3 的 **NAND / eMMC** 版本（`uboot_failsafe` 只驱动 SPI NOR）；❌ 其它 SoC（ZX297510 等，除非自备 `--stage1/--stage2` 并自行确认地址）；❌ 无法用 Joselito 漏洞绕过的 secure boot 固件；❌ `zloader` 分区（脚本**拒绝写**） |
| **高危目标** | `full`（整片）、`uboot`、`nvrofs`、`imagefs`、`custom`：写错会破坏引导 / 基带 / 校准数据导致变砖，**务必先备份** |

> 刷机有风险。脚本仅用于你自己拥有的设备；首次使用请先用「备份」功能把整片 flash 读出来留底。

---

## 2. 电脑端要求（不用装任何东西）

- **Python 3.8 及以上**（Windows 安装时勾选 *Add python.exe to PATH*；Linux / macOS 一般自带）
- **不需要** `pyserial` / `pyusb` / `pip install` 任何包：
  - Windows：脚本用 `ctypes` 直接调 `kernel32` 的串口 API（`CreateFileW` / `SetCommState` / `ReadFile` / `WriteFile`）；
  - Linux / macOS：用 `termios` + `select`；
  - 串口扫描：Windows 查注册表 `HKLM\SYSTEM\CurrentControlSet\Enum\USB` 下的 `VID_19D2&PID_0256&MI_00`（DL1，自动排除 `MI_01` 的 DL2）；Linux 读 `/sys/class/tty/ttyACM*/device` 的 `idVendor/idProduct/bInterfaceNumber`。
  - 只有在 `--usb-bulk` 时才尝试导入 `pyusb`（可选，一般用不到）。
- **驱动**：Windows 10/11 自带 `usbser` 驱动，设备进入下载模式后设备管理器会出现 `DL1 Interface (COMx)`；老系统（Win7 等）才需要装 ZTE USB 驱动。
- **硬件**：拆后盖，露出主板背面 4 个调试焊盘 `BOOT / TX / 1.8V / RXD`（见 `img/Debug-Pins-Label.jpg`）。

---

## 3. 桌面双击使用（Windows，推荐）

### 3.1 放到桌面

把仓库 `tools/desktop/` 里的内容复制到桌面，保持结构：

```
桌面/
├── UZ901救砖.bat          ← 双击这个
└── UZ901救砖工具/
    ├── zx_rescue.py       ← 主程序（与 scripts/zx_rescue.py 完全一致）
    └── 使用说明.txt       ← 纯文本版简明说明
```

`UZ901救砖.bat` 会自动依次尝试：`py -3` → `python` → `python3` →
`%LOCALAPPDATA%\Programs\Python\Python3*` → `%ProgramFiles%\Python3*` → 本机 WorkBuddy 自带 Python。
都找不到时会提示去 <https://www.python.org/downloads/windows/> 安装（勾选 Add to PATH），装完再双击即可。

### 3.2 菜单

双击后出现中文菜单：

```
======================================================================
  ZX297520V3 / UZ901 一键救砖工具   v1.1.0
  适用: ZX297520V3 + SPI NOR 闪存（UZ901 V1.6 8MB 已实测；
        其它同平台设备按设备报告的闪存容量与分区表校验）
  免安装: 不需要 pip 安装任何组件；Windows 10/11 自带串口驱动
======================================================================

  1) 刷写 rootfs 镜像（最常用：修复系统 / 换定制系统）
  2) 刷写其它分区或整片恢复（高级，高风险）
  3) 只进入 Web Failsafe（可选自动 / 手动打开浏览器）
  4) 备份设备 flash
  5) 查看设备状态
  6) 离线自检
  0) 退出
请选择 [0-6]:
```

| 菜单 | 流程 |
|---|---|
| **1 刷 rootfs** | 输入镜像路径（可直接把文件拖进黑窗口，回车默认取同目录 `rootfs_flash.bin`）→ 显示镜像大小/MD5/SHA256 与目标分区 → 输入大写 `YES` 确认 → 等待短接 → 自动引导 → 按设备报告校验 → 上传 / 擦除 / 写入 / 回读校验 → 重启 |
| **2 其它分区** | 再选 `full / imagefs / uboot / nvrofs / userdata / custom`，之后同 1（高危分区会额外警告） |
| **3 只进 Web Failsafe** | 询问「进入 Web Failsafe 后自动用默认浏览器打开界面? [Y/n]」：`Y` 自动打开 `http://192.168.72.1/`；`n` 只打印地址，自己手动在浏览器打开 |
| **4 备份** | 选分区（默认 `full` 整片）→ 保存路径（默认 `<part>_backup_<时间>.bin`）→ 自动进 Failsafe 后读取 |
| **5 状态** | 打印 Failsafe 版本、闪存型号/容量、分区表、bootargs、memtest |
| **6 自检** | 离线自检，不接设备也能跑（校验内嵌引导 + 模拟刷写全流程） |

操作结束回到菜单；选 `0` 退出后窗口会停住（`请按任意键继续...`），方便看结果。

---

## 4. 短接进入下载模式（一次性硬件动作，脚本会一直等）

1. 拆后盖，找到主板背面焊盘：`BOOT / TX / 1.8V / RXD`；
2. **拔掉 USB、断开电池**；
3. 用镊子把 `BOOT` 与 `1.8V` 短接并保持；
4. 插入 USB 上电，等 Windows 出现 `DL1 Interface (COMx)` 后**松开短接**；
5. 脚本自动识别 DL1 串口并接管，之后不用再碰设备。

> 脚本默认最多等 1800 秒（`--wait 0` 一直等，Ctrl-C 可随时退出）。
> 超时会打印当前串口列表；仍找不到时检查短接是否牢靠、换 USB 口/线，或 `--port COM22` 手动指定。

---

## 5. 进入 Web Failsafe 后：自动或手动用浏览器操作

- **自动**：菜单 3 选 `Y`；或命令行 `python zx_rescue.py ramboot --browser`
  → 等 `http://192.168.72.1/` 上线后调用系统默认浏览器打开（`webbrowser.open`）。
- **手动**：菜单 3 选 `n`；或命令行 `python zx_rescue.py ramboot --no-browser`（默认）
  → 只打印地址，自己打开浏览器访问 `http://192.168.72.1/`。
- 打不开时等 10~20 秒，确认电脑网卡已拿到 `192.168.72.x` 地址（RNDIS 网卡），再刷新。
- 页面里可以：查看闪存/分区/启动参数、备份、上传镜像、擦除/写入、重启等（与脚本用的是同一套 HTTP 接口）。

---

## 6. 命令行用法

```sh
python zx_rescue.py                       # 交互式菜单（双击入口等价）
python zx_rescue.py menu                  # 同上

# 刷 rootfs（最常用）
python zx_rescue.py flash rootfs_flash.bin

# 设备已在 Failsafe 时跳过短接引导
python zx_rescue.py flash rootfs_flash.bin --no-ramboot

# 整片恢复（镜像必须等于设备报告的闪存容量；UZ901 为 8,388,608 字节）
python zx_rescue.py flash full_8M.bin --part full --yes

# 刷其它分区
python zx_rescue.py flash imagefs.bin --part imagefs
python zx_rescue.py flash uboot.bin --part uboot --yes

# 只进 Web Failsafe（自动 / 手动打开浏览器）
python zx_rescue.py ramboot --browser
python zx_rescue.py ramboot --no-browser

# 备份 / 状态 / 自检
python zx_rescue.py backup full -o backup_8M.bin
python zx_rescue.py backup rootfs -o rootfs_backup.bin
python zx_rescue.py status
python zx_rescue.py self-test
```

### 6.1 子命令

| 子命令 | 说明 |
|---|---|
| `menu`（或不带参数） | 交互式菜单 |
| `flash <image> [--part rootfs\|full\|imagefs\|uboot\|nvrofs\|userdata\|custom] [--target X]` | 刷写镜像：引导 → 校验 → 上传 → 擦除 → 写入 → 回读校验 → 重启 |
| `backup [part] [-o FILE]` | 通过 Failsafe `/backup` 读整片或某分区 |
| `ramboot [--browser\|--no-browser] [--no-wait-web]` | 只做两段式 RAM 引导进 Web Failsafe |
| `status` | 查看 Failsafe 状态 |
| `self-test` | 离线自检（无需硬件，CI 也会跑） |

### 6.2 通用选项

| 选项 | 默认 | 说明 |
|---|---|---|
| `--web-url URL` | `http://192.168.72.1` | Web Failsafe 地址 |
| `--web-wait N` | `120` | 等待 Web 上线的秒数 |
| `--port PORT` | 自动 | 手动指定串口（`COM22` / `/dev/ttyACM0`）；不指定时自动找 DL1 |
| `--usb-bulk` | 关 | 走 pyusb 原始 USB bulk 端点（需要 pyusb + WinUSB/libusb 驱动） |
| `--wait N` | `1800` | 等待设备进入下载模式的秒数，`0` = 一直等 |
| `--stage1 FILE` / `--stage2 FILE` | 内嵌 | 替换 openloader / uboot_failsafe |
| `--sram 0x...` / `--ddr 0x...` | `0x82000` / `0x21DF0000` | stage1 / stage2 加载地址 |
| `--no-exploit` | 启用 | 禁用 CVE-2026-40003 secure boot 绕过（仅调试） |

### 6.3 `flash` 专属选项

| 选项 | 说明 |
|---|---|
| `-y` / `--yes` | 跳过 `YES` 确认 |
| `--target X` | `--part custom` 时的目标（分区名或偏移，如 `0x00420000`） |
| `--no-ramboot` | 设备已在 Web Failsafe，跳过短接 / RAM 引导 |
| `--no-verify` | 跳过回读逐字节校验 |
| `--strict-verify` | 回读校验失败时直接报错退出（默认只警告） |
| `--no-reboot` | 刷完不自动重启 |
| `--backup-before FILE` | 刷写前先把整片 flash 备份到 FILE |

---

## 7. 镜像要求与校验规则

| 目标 | 要求 |
|---|---|
| `rootfs` | squashfs 4.0 + XZ（**必须 `-Xbcj armthumb`**），通常补齐到 3,244,032 B；小于分区大小也可以（只写前 N 字节）。设备端要求分区大小 ≥ 镜像大小 |
| `full` | 必须等于**设备报告**的闪存容量（UZ901 为 8,388,608 B）；本地先检查是 4~64MB 且为 4096 整数倍 |
| `imagefs` / `uboot` / `nvrofs` / `userdata` | 镜像大小 ≤ 设备该分区大小；分区必须在设备 `/get_partitions` 中存在 |
| `custom` | 需 `--target`；不做自动回读校验 |
| `zloader` | **禁止写**（脚本直接拒绝） |

刷写流程中的校验点：

1. **本地预检**：`rootfs` 超过 UZ901 布局只警告（兼容其它机型），`full` 大小异常直接报错；
2. **设备校验**（权威）：`/get_flash_info` 的容量 + `/get_partitions` 的分区名/大小，不匹配在**擦写前**中止；
3. **上传**：校验设备收到的字节数；设备 `/upload` 回显的摘要不可靠时（部分 failsafe 固件 hex 表被改过）只警告、不误报，以回读为准；
4. **回读校验**：`/backup?part=<目标>` 流式读回，与镜像逐字节比对，并打印 sha256；
5. **重启**：`/reboot` 后提示拔 USB 冷启动。

> 定制 rootfs 请保留 `/bin/busybox`、`/etc/rc`、`/sbin/zte_ufi` 三个文件不被修改，
> 否则内核 `verify_app` 校验失败，开机约 29 秒后会自动复位（详见 `flash-and-rescue.md`）。

---

## 8. 常见问题（FAQ）

**Q1：双击 bat 一闪而过 / 提示找不到 Python？**
装 Python 3.8+ 并勾选 *Add python.exe to PATH*；或者用命令行 `python zx_rescue.py menu` 看报错。
窗口最后有 `pause`，正常不会一闪而过；若被杀毒软件拦截请放行。

**Q2：脚本一直等设备，找不到 DL1 串口？**
① 确认短接的是 `BOOT` 与 `1.8V`；② 保持短接再插 USB；③ 设备管理器应出现 `DL1 Interface (COMx)`；
④ 超时输出会列出当前所有串口，可用 `--port COM22` 手动指定；⑤ 换 USB 口/数据线；⑥ Linux 加入 `dialout` 组。

**Q3：`ramboot` 成功但浏览器打不开页面？**
等 10~20 秒让 RNDIS/DHCP 就绪；确认电脑拿到 `192.168.72.x` 地址；检查是否被其它网卡占用该网段；
也可先 `python zx_rescue.py status` 看 Failsafe 是否在线。

**Q4：上传后提示「设备回报的摘要与本地 MD5 不一致」？**
不是错误。部分 `uboot_failsafe` 的 `/upload` 回显摘要是伪 MD5，脚本只按长度确认上传，
真正的完整性由写入后的**回读逐字节校验**保证。若回读失败，先 `status` 排查再重刷。

**Q5：刷完设备没反应？**
软重启后 USB 不会立即重新枚举：**拔掉 USB 再插上**（冷启动），等 30~60 秒；
电脑应出现 RNDIS 网卡，浏览器访问 `http://192.168.100.1/`，定制系统 SSH `admin@192.168.100.1`。

**Q6：提示「设备分区表中没有 xxx」或「镜像超过设备分区大小」？**
说明镜像与当前设备不匹配（例如把 UZ901 的 rootfs 刷到别的分区布局上）。
用 `status` 或 `backup` 确认设备实际分区表；不要用 `--part` 硬刷。

**Q7：能不能不装 Python？**
Windows 上没有 Python 时 bat 会提示安装地址；Python 安装包约 25MB，装一次即可，之后不需要再装任何东西。
（本工具不再依赖 pyserial，也不需要管理员权限。）

**Q8：Linux / macOS 怎么用？**
`python3 zx_rescue.py menu` 或直接用命令行子命令；串口自动扫描 `/dev/ttyACM*` / `/dev/ttyUSB*`
（按 `19d2:0256` 的 interface 00 匹配 DL1），权限不足时 `sudo usermod -aG dialout $USER` 后重新登录。

---

## 9. 相关文件

| 路径 | 说明 |
|---|---|
| `scripts/zx_rescue.py` | 主脚本（单文件，内嵌 openloader + uboot_failsafe） |
| `tools/desktop/UZ901救砖.bat` | Windows 桌面双击入口（自动找 Python，启动菜单） |
| `tools/desktop/使用说明.txt` | 桌面版简明说明（复制到 `UZ901救砖工具/`） |
| `tools/desktop/zx_rescue.py` | 主脚本副本（与 `scripts/zx_rescue.py` 同步） |
| `docs/flash-and-rescue.md` | 完整刷机/救砖原理、分区表、备份、编程器恢复、注意事项 |
| `.github/workflows/build.yml` | CI：`tools` 任务会跑 `py_compile` + `self-test` 校验脚本 |
