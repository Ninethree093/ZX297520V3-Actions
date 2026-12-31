# Step 4：P2 自编内核可行性评估

> 结论：**技术上可行且已完成真机验证；但没有原厂闭源 `cpko` 时 4G/AT 不可用，是否替换还需要按需求决定。**
>
> **2026-12-25 更新**：第 3 节的“编译 + 打包”已打通，GitHub Actions 的 kernel job 能稳定产出
> Image + uImage + 20 个 LZMA 分块（总计 1,892,067B，远低于 2,991,239B 的 stock 预算）。
>
> **2026-12-28 更新**：自编内核已通过 mainline U-Boot **RAM 引导在真机启动**（不写 flash）：
> 调试版走完 initcall、挂原厂 squashfs rootfs，nvrofs/zram/WiFi AIC8800 AP 全通；
> 普通版启动到原厂用户态（原定制 rootfs，`19d2:0581` RNDIS 复合设备，Web/8080 API 正常）。
> 逐版记录见 `docs/p2-kernel-build.md` 第 8 节，经验与踩坑见 `docs/p2-kernel-debug-lessons.md`。
> **2026-12-31 更新（路线 2 冷启动成功）**：无 EOS LZMA 块 + bypass stub 已使自编内核经 stock U-Boot 冷启动成功（dbg31 修看门狗、dbg32 修 SSH `CONFIG_ARM_THUMB=y`，见 `p2-kernel-debug-lessons.md` 3.9/3.10 与 `p2-kernel-build.md` 第 8 节）。但真机核对发现自编内核相对原厂缺两块闭源件：① `cpko`（静态链接在原厂 Image 中，4G/AT/语音/NV/PS 休眠不可用）；② UFI LED 驱动（`CONFIG_LEDS_ZX297520UFI` 源文件不在公开树、Makefile 被注释，`/sys/class/leds` 不存在）。因此：**日常保留 4G/AT 与 LED 应使用原厂内核 + 定制 rootfs；自编内核作为研究/实验资产，可按需通过 SSH 换块切换（见 `docs/flash-and-rescue.md` 第 8 节）；保留 4G/AT 的前提下想让自编内核也支持 4G 的路径评估见本文第 5 节**。

---

## 1. 先问：真的需要自编内核吗？

Step 0 已确认本机内核（3.4.110-rt140）是**全内建、无 MODULES** 的。对照最初想通过新内核获得的能力：

| 需求 | 内核需要什么 | 用户态能否替代 | 本机现状 / 判断 |
|---|---|---|---|
| 外置存储 ext4/vfat | `EXT4_FS`、`VFAT_FS` | 不能 | **无 SD 卡槽（mmc1 无卡）、无 USB Host**，没有可挂的存储设备 → 无需求 |
| FUSE | `FUSE_FS` | 不能 | 没有用户态文件系统要挂（无外置存储） |
| VPN（WireGuard/OpenVPN） | `/dev/tun` 已有；wireguard 需内核模块，openvpn 需 openssl | TUN 已在，但 openvpn 静态约 2–3MB、wireguard-go 约 5–8MB | rootfs 余量 ~430KB、RAM 22MB → 放不下；且随身 WiFi 场景需求低 |
| 透明代理（TPROXY） | `xt_TPROXY`、`xt_socket`、`nf_tproxy` | 不能（但可做普通 REDIRECT，已有） | 代理程序本身也放不下（见上） |
| 可加载模块 | `CONFIG_MODULES` | — | 所有驱动已内建，没有要动态加载的东西 |
| `/proc/config.gz`、kallsyms | `IKCONFIG`、`KALLSYMS` | — | 仅调试便利，不值得为它换内核 |
| 更多 netfilter match（statistic/time/owner 等） | `NETFILTER_XT_MATCH_*` | 部分可用现有 `state/limit/mac/mark/iprange/tos/dscp` 组合 | 现有规则够用（去广告已由 dnsmasq 解决） |
| USB gadget 新模式（f_hid/f_fs） | gadget 驱动 | 现有 `g_android` 已支持 adb/mass_storage/mbim/diag/rndis/acm | 够用 |
| 文件系统级提速/裁剪 | — | — | 无收益 |

→ 结论：**当前所有已落地功能（调频、LED、状态 CLI、htb 限速、DNS 去广告、zram swap）都在用户态完成，零内核风险。**

---

## 2. 如果要做：约束与障碍

### 2.1 存储约束（最硬）

- `imagefs`（mtd3）4,224KB，已用 4,160KB，**余量仅 64KB**（jffs2，`df` 实测 98%）。
- 其中内核部分为 23 个 `cpuap_*.lzma` 分块，合计 **2,991,239 字节**；其余是基带固件 `cpuphy_*.lzma`、`evb_cpurpm.img`、nvr 表等。
- 现有内核：原始 ARM Image 5,788,340B → 每 262,144B 为一块独立 LZMA_ALONE 压缩（字典 8MB，lc3/lp0/pb2，文件头 `5d 00 00 08 00 …`），压缩比约 0.517。
- 因此新内核（含 uImage 头 + 384B 填充）**LZMA 后总大小必须 ≤ 2,991,239 + ~65,000 ≈ 3.05MB**。
- 新内核一旦开启 MODULES/EXT4/FUSE/更多 xt 等，未压缩体积通常 +1~2MB（→ 压缩后 +0.5~1MB），**会超出余量**，必须同步裁剪（去掉未用驱动、调试、aic8800 的多余芯片支持、NAND 等）。

### 2.2 配置（.config）缺失

- 本机内核无 `IKCONFIG`、无 `KALLSYMS`，配置无法从镜像恢复（见 `kernel-analysis.md`）。
- 公开源码树 `zx297520v3-mainline/linux-3.4` **没有 297520v3 / 8M NOR 的 defconfig**，最接近的 `zx297510ufi_defconfig` 与本机实测差异很大（MODULES/IKCONFIG/KALLSYMS/IPTABLES/MAC80211/PPP 全不同，还多了 LCD/音频）。
- 只能以实测证据（`/sys/module`、`/proc/filesystems`、`/proc/iomem`、`/sys/class/*`、iptables 列表、驱动源码里的 `pr_fmt` 路径）重建配置，并逐项验证外设（WiFi AIC8800、基带 RPM/AT、USB gadget、cpufreq/cpuidle、PMIC、SPI NOR、LED/按键）。工作量以“天”计，且容易出现“能开机但 WiFi/4G 不通”这类隐性回归。

### 2.3 工具链

- 原内核由 **gcc 4.9.4 (Buildroot 2015.08.1-svn2614)** 编译；3.4 + PREEMPT_RT 补丁对现代 gcc/clang 不友好（`-Werror`、内联汇编、`asm` 约束、老的 `time_t` 假设等）。
- 现实做法：用 Buildroot 2015.08.1（或 Bootlin 归档的同代 gcc 4.9 ARM 软浮点 uclibc 工具链）搭一个交叉工具链；zig/clang 不适合 3.4 内核。
- 源码树里 `arch/arm/mach-zx297520v3/` 有 `MIN_VERSION`（16M NOR）与 `MIN_8M_VERSION`（8M NOR）选项，需要确认 UFI 8M 板型的板级配置与设备树/板文件。

### 2.4 打包与刷写

- 内核格式已完全摸清：
  - 384 字节 0x00 填充 + 64 字节 uImage 头（`load=ep=0x20448000`、`type=2`、`comp=0`、`name=Linux-3.4.110-rt140`、hcrc/dcrc 需重算）+ 原始 ARM Image；
  - 再按 262,144B 切片，每片单独 LZMA_ALONE（dict 8MB）压缩为 `cpuap_00.lzma …`，最后一片可为任意长度。
  - 可用 `mkimage -A arm -O linux -T kernel -C none -a 0x20448000 -e 0x20448000 -n Linux-3.4.110-rt140 -d Image uImage` 生成头，再脚本切片压缩。
- 写入 mtd3(imagefs) 的两种方式：
  1. 运行中 `mount -o remount,rw` 后替换 `/mnt/imagefs/cpuap_*.lzma`（jffs2 写 NOR，掉电有损坏风险；但 imagefs 有 4.2MB 备份可恢复）；
  2. 重新生成整块 imagefs jffs2 镜像经 failsafe 写入 mtd3（需要确认 uboot_failsafe 是否支持 mtd3 写入接口——现有 `flash_failsafe.py` 只封装了 mtd4；failsafe Web 可能有其他分区接口，未验证）。
- U-Boot 对内核的校验：uImage 自带 CRC32（bootm 会校验，重算即可）；是否还有额外校验（镜像名/大小/安全启动）**未知**，需实测。
- 回滚：整片 8MB 备份 + imagefs 单独备份；最坏用编程器写回。

### 2.5 风险

- 半砖风险：写 imagefs 时掉电/出错 → 无法启动，需要 failsafe 或编程器恢复（有备份则可恢复）。
- 时间成本：重建配置 + 调试外设 + 多轮刷写验证，远高于收益。
- 维护成本：厂商内核树是 2015 年的，后续无更新。

---

## 3. 若启动 P2 的最小验证路线（按顺序）

1. **备份**：整片 8MB（已有）+ 单独备份 mtd3(imagefs) 4,224KB 原始内容 + 当前 `cpuap_*.lzma` 分块。
2. **搭工具链**：Buildroot 2015.08.1 生成 `arm-buildroot-linux-uclibcgnueabi`（软浮点）gcc 4.9.x，或同代 Bootlin 工具链。
3. **重建配置**：以 `zx297510ufi_defconfig` 为底，按 `kernel-analysis.md` 2.3 的实测清单逐项打开/关闭；先只求“同配置复现”：
   - 编译出 Image，对比体积（应接近 5,788,340B）；✅ 已完成：`scripts/kernel/build-kernel.sh` + `uz901_8m.fragment`，产物 5,016,804B（见 `p2-kernel-build.md`）
   - 打包成 uImage + LZMA 分块，确认总大小 ≤ 2.99MB。✅ 已完成：20 块共 1,892,067B
4. **只读验证**：确认新内核的 uImage CRC 正确、能通过现有 `openloader/uboot_failsafe` 加载（failsafe 本身是 U-Boot，可先验证 `bootm` 能否引导 RAM 中的测试内核，不动 flash）。
5. **小步替换**：在确认第 4 步可行后，才考虑改 imagefs（先备份、一次只改内核、保留原分块可回滚）。
6. **逐项回归**：开机、WiFi（hostapd nl80211 ax）、4G（PPP/AT）、USB RNDIS/ADB、Web 后台、SSH、`uz901 status`、`/proc/swaps`。

---

## 4. 建议

- **已有成果（RAM 引导，零 flash 风险）**：自编内核已在真机跑通 rootfs/用户态/WiFi，可用于验证内核侧修改（如驱动、文件系统、netfilter 选项）；但这仍依赖串口/复位或短接，不等于可量产的替换。
- **是否落盘（写 imagefs）**：写 imagefs 后若新内核起不来，只能靠 BootROM 短接 + failsafe/编程器恢复（见 `docs/p2-kernel-debug-lessons.md` 第 6 节）；在验证好回滚路径前不要动 imagefs。
- **观察**：关注 `zx297520v3-mainline` 是否放出 297520v3/8M 的 defconfig、UZ901 板级文件或 `cpko` 替代方案；若出现，P2 的门槛会大幅下降。
- **触发条件**：只有在明确需要“内核级透明代理/可加载模块/新的文件系统”且愿意承担半砖恢复成本时，再写 flash。

---

## 5. 2026-12-31：保留 4G/AT 的路线评估（供决策）

现状约束：
- 原厂内核 `CONFIG_MODULES=n`、无 KALLSYMS/IKCONFIG；原厂 `cpko`（小区选择/SIM/鉴权/数据网络接口/AT/语音/NV/PS 休眠）是**静态链接进原厂 Image** 的闭源 blob（原厂 Image 里能搜到 `zCatAgt`/`zOss_NvItem`/`zpsi` 等字符串；公开树只有 `drivers/cpko/cpko_main.c` 这个 `obj-m` 外壳，没有 blob 源文件/二进制）。公开树构建时 49 个 modem/cpko 符号走 `cpko_stub.c` 的 `__weak` 桩（返回 0）。
- 原厂 UFI LED 驱动 `CONFIG_LEDS_ZX297520UFI`（`zx297520_led.o`/`led_sn3216.o`）在公开树 `drivers/leds/Makefile` 被注释、源码缺失；`zx297520v3-ufi-devices.c` 里 `&leds_device` 被注释 → 自编内核无 `/sys/class/leds`。
- imagefs 4,224KB，装不下两套内核（原厂 2.99MB + 自编 1.9MB > 4.2MB）。

| 方案 | 做法 | 保留 4G/AT | 成本/风险 | 结论 |
|---|---|---|---|---|
| **A. 原厂内核 + 定制 rootfs**（推荐） | 把 `imagefs_backup/` 的原厂 23 块 `cpuap_*.lzma` 上传回 imagefs（删掉 `kern_*`/`cpuap_00.lzma`），冷启动；定制 rootfs 三文件哈希与厂商一致，`verify_app` 通过 | ✅（与原厂完全一致） | 10 分钟、可回滚（`imagefs_backup_orig.bin` + `zx_rescue.py`） | **日常使用选它**；用户态工具（uz901/Web/8080/SSH/去广告/QoS/zram）全部保留，LED 也回来 |
| B. 原厂内核 + 二进制小补丁 | 在原厂 Image 上做少量定点二进制修补（如去 `verify_app`、改某处逻辑），按原厂分块格式重打包上传 | ✅ | 每次改动都要反汇编定位；只适合少量明确改动 | 有明确内核级小需求时再做 |
| C. 把 cpko 移植/逆向进自编内核 | 从原厂 Image 切出 cpko 代码+数据并重定位到自编内核布局；或重写 cpko | ❌ 极难 | 无符号/无重定位信息、静态链接、5.79MB 二进制里剥离 + 完整二进制重链接；重写 = 重做 LTE 控制面 | **不建议**；投入以月计、成功率低 |
| D. 主线内核 + 社区 LTE | 等 `zx297520v3-mainline` 的 srsUE 重写 / 用户态 cpko 模拟 | 暂不可用 | 社区尚未完成；8MB NOR/32MB RAM 也更紧 | 持续观察，不作为近期依赖 |
| E. 双内核按需切换 | 两套块只存本地，需要时 SSH 上传替换（30 秒级），冷启动生效 | 用原厂时 ✅ | 无额外风险；同一时刻只能一套 | 作为 A 的附带能力保留 |

建议：**先做 A 恢复 4G/AT（同时 LED 恢复），自编内核（dbg32）作为实验资产保留在 `fw/work/ramboot/bypass/` 与 `kernel_dbg32/`，需要时按 E 切回**。若未来确需内核级功能，优先评估 B（原厂二进制小补丁）或等 D（社区主线 4G）。
