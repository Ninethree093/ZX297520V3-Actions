# ZX297520V3-Actions

面向 **ZTE UZ901 随身 WiFi（ZX297520V3 / Cortex-A53 r0p4、AArch32、软浮点 / 8MB SPI NOR / Linux 3.4.110-rt140）** 的定制 rootfs 叠加层、工具链、刷机救砖手册、自编内核与 GitHub Actions 构建流程。

> 本仓库**不包含任何厂商二进制固件**（busybox、zte_ufi、内核、基带固件等均不在此仓库）。  
> 仓库内容 = 我们新增/修改的脚本与 C 源码 + 打包脚本 + 刷机文档 + CI 流程。  
> 打包镜像需要你自备一份从自己设备备份/解包得到的原厂 rootfs。  
> 例外：`scripts/zx_rescue.py` 内嵌了 `openloader` 与 `uboot_failsafe` 两个**开源**引导文件（附 SHA256），用于一键救砖。

---

## 这个项目做了什么

在保留原厂全部功能（4G 上网、Web 后台、WiFi 热点、短信、USB RNDIS、ADB 等）的前提下，把原厂 2.1MB 的 Web 后台替换为 31KB 单页后台，省出的空间装上常用工具，并补上原厂缺失的运维能力：

| 能力 | 说明 | 实现 |
|---|---|---|
| SSH | dropbear，`admin/12345678`（uid 0），去掉 telnet | 已有，见 `overlay/usr/sbin/wb-boot.sh` 调用链 |
| 文件管理 / 编辑 | `nnn` 4.9 + `nnn-open`（自动区分文本/二进制）、`nano` 8.2 | rootfs 工具层 |
| 网络工具 | `mtr`、`pv`、`pfetch`、`cmatrix`、`dash` | rootfs 工具层 |
| **`uz901` 工具箱** | 状态总览、调频开关、LED 控制、htb 限速、dnsmasq 去广告/自定义上游、zram 交换 | `overlay/usr/bin/uz901` + `src/` 小工具 |
| **Web 工具页** | 后台新增「工具」标签：调频 / LED / 限速 / DNS 去广告 / 交换空间，状态页新增系统资源卡片；后端 `uz901d`（:8080 JSON API，token 认证） | `overlay/etc_ro/web/index.html` + `src/uz901d.c` |
| **zram swap 真正生效** | 原厂 `/etc/rc` 本来就写了 `mkswap /dev/zram0; swapon /dev/zram0`，但自带 busybox 没编 `swapon` applet → 一直没生效；补一个 21KB 的 `/sbin/swapon` 即可 | `src/swapon.c` |
| **DNS 去广告** | dnsmasq 10.0 的 `conf-dir` 机制 + AdAway 列表（6538 条，145KB，`addn-hosts`） | `overlay/etc/dnsmasq.conf` + `overlay/etc/uz901/hosts.block` |
| 启动自愈 | 每次开机恢复用户保存的调频/LED/QoS 设置，确保 dnsmasq 读到自定义规则 | `overlay/usr/sbin/wb-uz901.sh` |
| **自编内核（P2）** | 3.4.110-rt140 内核已从头编译并在真机 RAM 引导成功：挂原厂 squashfs rootfs、nvrofs、zram、WiFi AP 全通；普通内核启动到原厂用户态（Web/RNDIS） | `scripts/kernel/build-kernel.sh` + `uz901_8m.fragment`，见 `docs/p2-kernel-build.md`、`docs/p2-kernel-debug-lessons.md` |
| **一键救砖脚本** | 单文件 `scripts/zx_rescue.py`（零第三方依赖）：交互式菜单 / 命令行；自动等待 BootROM 下载模式 → openloader 两段式 RAM 引导 → uboot_failsafe → 上传/擦除/写入/回读校验/重启；进 Failsafe 后可自动或手动开浏览器；支持整片/分区备份与状态查询；按设备报告校验闪存容量与分区 | `scripts/zx_rescue.py` + `tools/desktop/` |

---

## 目录结构

```
.
├── .github/workflows/
│   ├── build.yml                 # CI：交叉编译小工具 + 校验 overlay + 自编内核（debug_console 可选）
│   └── uboot-ramboot.yml         # 手动构建 U-Boot（RAM 引导测试用）
├── docs/
│   ├── flash-and-rescue.md       # 刷机与救砖方法（BootROM 短接 → openloader → uboot_failsafe → RNDIS 刷写）
│   ├── zx-rescue-guide.md        # 一键救砖脚本使用文档（适用设备范围 / 桌面双击 / 菜单 / 命令行 / FAQ）
│   ├── kernel-analysis.md        # Step 0：从 imagefs 还原内核、配置推断（无 MODULES / 无 IKCONFIG / 有 zram+swap）
│   ├── uz901-toolbox.md          # uz901 命令完整用法
│   ├── p2-kernel-evaluation.md   # Step 4：自编内核可行性评估（P2）
│   ├── p2-kernel-build.md        # Step 4：P2 自编内核构建记录（编译打包 + dbg22→dbg30 真机时间线）
│   └── p2-kernel-debug-lessons.md# Step 4 附：无 UART 调试通道设计、踩坑与验证经验总结
├── tools/desktop/                # 桌面双击入口：UZ901救砖.bat + 使用说明.txt + zx_rescue.py 副本
├── overlay/                      # 叠加到原厂 rootfs 的文件（路径与 squashfs 内一致）
│   ├── etc/dnsmasq.conf
│   ├── etc/uz901/hosts.block
│   ├── etc_ro/web/index.html     # 自建单页后台（含工具页）
│   ├── sbin/swapoff
│   ├── usr/bin/uz901
│   └── usr/sbin/{wb-boot.sh,wb-uz901.sh}
├── src/
│   ├── swapon.c                  # swapon/swapoff 极简实现（musl 静态，21KB）
│   ├── uz901-http.c              # 极简 HTTP/1.0 GET 客户端，用于读本机 goahead 状态接口（23KB）
│   └── uz901d.c                  # Web 工具页 JSON API 服务（:8080，67KB）
└── scripts/
    ├── build-tools.sh            # zig cc 交叉编译两个小工具
    ├── make_image.sh             # 叠加 overlay → mksquashfs(xz+armthumb) → 补零到 3,244,032B
    ├── gen_pseudo.py             # 生成 mksquashfs 伪文件（权限修正）
    ├── pad_image.py              # 补零到 rootfs 分区大小
    ├── mk_hosts_block.py         # AdAway hosts → 紧凑 hosts.block
    ├── adaway-hosts.txt          # AdAway 默认列表快照（CC-BY 3.0）
    ├── zx_rescue.py              # 一键救砖/刷机脚本（内嵌 openloader + uboot_failsafe，单文件可分享）
    ├── flash_failsafe.py         # 早期刷写脚本：只通过 RNDIS Web 接口刷写 rootfs
    └── kernel/                   # P2 自编内核与 RAM 引导：build-kernel.sh / build-uboot.sh /
                                  #   ramboot_test.py / mkprobe_uimage.py / extract_ring.py / *.fragment
```

---

## 快速开始

### 1) 本地构建（Linux / macOS / WSL）

```sh
# 依赖: zig >= 0.13、squashfs-tools (mksquashfs 支持 -comp xz -Xbcj armthumb)、python3
sh scripts/build-tools.sh build

# 准备基础 rootfs（从你自己设备的 mtd4 备份解包）
unsquashfs -d base_rootfs vendor_rootfs.bin

# 叠加 overlay 并打包（会打印 verify_app 三文件 SHA256，必须与厂商一致）
MKSQUASHFS=mksquashfs sh scripts/make_image.sh base_rootfs build out
# 产物: out/rootfs_new.bin（squashfs）、out/rootfs_flash.bin（补零到 3,244,032 字节，可直接刷 mtd4）
```

### 2) GitHub Actions

- push / PR 自动运行 **`tools`** 任务：下载 zig、交叉编译 `uz901-http` / `swapon` / `uz901d`、`sh -n` 检查所有脚本、校验 `hosts.block` 格式与可复现性，产物在 Artifacts（`uz901-tools`）。
- 若在仓库 **Settings → Variables** 里配置 `BASE_ROOTFS_URL`（指向你自备的基础 rootfs tar.gz 直链），**`image`** 任务会额外组装并校验 `rootfs_flash.bin`，校验三文件哈希并上传 Artifacts（`rootfs-flash-image`）。
  > 不建议把厂商 rootfs 直接提交到公开仓库；用私有 release/对象存储 + 变量引用更合适。

### 3) 刷机 / 救砖（一键脚本，零依赖）

```sh
# 不需要 pip 安装任何组件：串口直接走系统 API（Windows kernel32 / Linux·macOS termios）
python scripts/zx_rescue.py                 # 交互式菜单（双击桌面脚本走这里）
python scripts/zx_rescue.py flash rootfs_flash.bin   # 刷 rootfs：自动等待短接 → RAM 引导 → 上传/擦写/回读校验 → 重启
python scripts/zx_rescue.py ramboot --browser        # 只进 Web Failsafe 并自动开浏览器（--no-browser 则手动）
python scripts/zx_rescue.py backup full -o backup_8M.bin   # 先备份整片 8MB
python scripts/zx_rescue.py status         # 查看 failsafe 状态 / 闪存 / 分区表
python scripts/zx_rescue.py self-test      # 离线自检（CI 也会跑）
```

**桌面双击（Windows）**：把 `tools/desktop/` 里的 `UZ901救砖.bat` 和 `UZ901救砖工具/` 文件夹一起放到桌面，双击 `.bat` 即可打开菜单（自动探测 Python 3.8+；没有 Python 会提示下载地址）。

- 脚本是**单文件**，内嵌 `openloader` + `uboot_failsafe`（SHA256 已固定），可以单独发给别人；只需要 Python 3.8+，无需第三方包；
- **适用设备范围**：主验证 UZ901 V1.6（ZX297520V3 + 8MB SPI NOR，6 分区）；其它 ZX297520V3 + SPI NOR 设备按设备 `/get_flash_info` 与 `/get_partitions` 回报校验闪存容量和分区大小；不适用 NAND/eMMC 版本、其它 SoC，`zloader` 分区禁止写；
- 设备已在 Web Failsafe 时加 `--no-ramboot` 跳过短接引导；整片恢复用 `--part full`（镜像必须等于设备报告的闪存容量，UZ901 为 8,388,608 字节）；
- 刷写前会显示镜像大小/MD5/SHA256 与目标分区，要求输入 `YES` 确认（`--yes` 跳过）；
- 进入 Web Failsafe 后可选自动开浏览器（`ramboot --browser` 或菜单 3 选 Y）或手动打开 `http://192.168.72.1/`；
- 详细用法、设备范围、选项与排障见 [`docs/zx-rescue-guide.md`](docs/zx-rescue-guide.md) 与 [`docs/flash-and-rescue.md`](docs/flash-and-rescue.md)。

手工流程与原理仍见 [`docs/flash-and-rescue.md`](docs/flash-and-rescue.md)。要点：

- **只刷 mtd4(rootfs)**，不动 imagefs/userdata/nvrofs/uboot/zloader；
- 刷机前必须先做整片 8MB 备份（`zx_rescue.py backup full`）；
- 通过 BootROM 短接（背面 `BOOT` + `1.8V` 焊盘）进入下载模式，载入 openloader + uboot_failsafe，再经 RNDIS `192.168.72.1` 写入 rootfs；
- **不要**在运行中的系统里擦写 rootfs（会半砖）；
- 内核 `verify_app` 会校验 `/bin/busybox`、`/etc/rc`、`/sbin/zte_ufi` 三个文件的 SHA256，任何一个被改，开机约 29 秒后自动复位。

---

## 关键事实（实测）

- 设备：ZTE UZ901 V1.6，ZX297520V3（**Cortex-A53 r0p4**，MIDR `0x410fd034`，AArch32 only、无 VFP/NEON、单核 UP；旧资料里写的 Cortex-A7 不正确），RAM 32MB（内核打印 `Memory: 27MB total`，原厂系统 `/proc/meminfo` 显示 22,116KB），SPI NOR 8MB（JEDEC `0x5E5017`，`spi-nor-dt` 识别为 `HS25LQ64A`；资料/编程器常写作 ZD25LQ64A）。
- 分区：`zloader 32K @0x0` / `nvrofs 224K @0x8000` / `uboot 160K @0x40000` / `imagefs 4224K @0x68000` / `rootfs 3168K @0x488000` / `userdata 384K @0x7A0000`。
- rootfs：squashfs 4.0 + XZ（必须 `-Xbcj armthumb`，flags `0x106e0`），只读；`/etc_rw -> /mnt/userdata/etc_rw`（jffs2 可写，余量很小）；`/tmp` tmpfs。
- 内核：`3.4.110-rt140 #2 PREEMPT RT`，gcc 4.9.4 (Buildroot 2015.08.1-svn2614)；uImage 头名 `Linux-3.4.110-rt140`，原始 ARM Image 5,788,340 字节（加载地址 `0x20448000`）；**无 CONFIG_MODULES、无 IKCONFIG、无 KALLSYMS**，全部内建（详见 `docs/kernel-analysis.md`）。
- 内核已内建但原厂没用上的能力：`zram`、`swap` 核心、`sch_htb/sch_cbq/sch_hfsc`、`cls_u32`、`sch_sfq`、cpufreq 6 个 governor、LED 触发器等 → 所以本项目的增强全部是**纯用户态**，零内核风险。
- 工具链：`zig cc -target arm-linux-musleabi` 可直接产出可用的静态 ARM 软浮点二进制（注意 zig 自带 musl 的 ARM `memccpy` 非标准，nnn 等依赖它的程序需规避）。

---

## 自编内核进展（P2，2026-12-27 ~ 12-28）

- 从公开源码树 `zx297520v3-mainline/linux-3.4` 用 gcc 4.9.2 编译的 3.4.110-rt140 内核（`scripts/kernel/build-kernel.sh`）已在真机通过 mainline U-Boot RAM 引导（`scripts/kernel/ramboot_test.py`，**不写 flash**）启动：
  - 调试版（`debug_console=true`，USB 日志通道）：完整走完 initcall、挂上原厂 squashfs rootfs，nvrofs（jffs2 LZMA）、zram、**WiFi AIC8800DC（SDIO）AP + br0 转发**全通；
  - 普通版（`dbg30`）：bootm 后 1s 接管 USB，11s 出现原厂定制 rootfs 的 `19d2:0581`（RNDIS+AT/LOG 复合设备），`http://192.168.100.1/index.html`、`:8080/api/state` 正常，`uname -a` 为自编内核。
- 关键修复（带条件生效）：hwlock 忙等旁路、timer refresh ACK 上限、`SOURCE_CLK_PERSISTENT=0` 切 26M `ap_timer4` clocksource、printk 不再阻塞 ttyS1 console（TXFF 忙等上限 + console lock=0）、spi-nor 补 5 个 8MB NOR id、`JFFS2_LZMA`、`PARTS_GUARD`、`sem_SysEntry` 初始化、`CONFIG_AIC8800_MIFI_EN=y`。
- 已知限制：公开源码树缺闭源 `cpko`，4G/AT 走 weak 桩（不可用）；把自编内核写入 flash（imagefs）后冷启动失败——原厂 U-Boot 的 `secure_verify()` 校验 AP 镜像签名，未签名内核过不了（表现为白灯无 USB），已回滚恢复，当前自编内核只能走 RAM 引导，见 `docs/p2-kernel-debug-lessons.md` 3.6；SSH 二次连接问题待跟进。
- 已用公开树编译出自制厂商 U-Boot（`scripts/kernel/build-uboot-stock.sh` + `.github/workflows/uboot-stock.yml`，产物 `uboot_flash.bin` 163,840B，已去掉 AP `secure_verify`）；但反汇编发现原厂 zloader 本身也会用 RSA-1024+MD5 验签 U-Boot 镜像（384B 签名头区须匹配 efuse puk_hash），且 BootROM 对 zloader 也验签，直接刷未签名 U-Boot 会被 zloader 拒绝，详见 `docs/p2-kernel-debug-lessons.md` 3.8。2026-12-28 实机验证：改 zloader 验签入口后重上电会被 BootROM 拒绝并回退 USB 下载模式（DL1/DL2），已用整片 `device_full_now.bin` 经 failsafe 恢复；结论是 BootROM 验 zloader、zloader 验 U-Boot 两级签名链，直接换自编 U-Boot 走 flash 的路线不可行（详见 lessons 3.8）。
- 详细踩坑与经验见 [`docs/p2-kernel-debug-lessons.md`](docs/p2-kernel-debug-lessons.md)，逐版时间线见 [`docs/p2-kernel-build.md`](docs/p2-kernel-build.md) 第 8 节。

---

## 致谢 / 参考

- [zx297520v3-mainline/linux-3.4](https://github.com/zx297520v3-mainline/linux-3.4)：ZTE 提供给 MF920U 的下游 3.4.110-rt140 内核源码（与本机同源，用于驱动/配置比对）
- [WifiChan/7520v3-u-boot](https://github.com/WifiChan/7520v3-u-boot)：`uboot_failsafe.bin` 来源
- [OpenWrt 论坛：Work in Progress Kernel for ZTE zx297520v3](https://forum.openwrt.org/t/work-in-progress-kernel-for-zte-zx297520v3/244707)：主线 6.18/7.4 移植经验、ZSP/LTE 调试、USB 免刷机引导流程（详见 `docs/p2-kernel-build.md` 第 7 节）
- [rva3/CVE-2026-40003](https://github.com/rva3/CVE-2026-40003) / `zx297520v3-loader`：BootROM secure boot bypass 与两段式 RAM boot 协议
- [Mio-sha512/uz901-v1.6](https://github.com/Mio-sha512/uz901-v1.6)：UZ901 硬件/恢复文档
- [AdAway/adaway.github.io](https://github.com/AdAway/adaway.github.io)：去广告 hosts 列表（CC-BY 3.0）
- 其他生态项目：`tuanziniubi/f32pro-toolkit`、`stefandoesinger/zx297520-kernel`、`Cloud370/zx297520v3-notes` 等

## 免责声明

刷机有风险，操作前务必备份整片 flash。本仓库内容按“现状”提供，不对变砖、数据丢失或设备损坏负责。仅用于你自己拥有的设备。
