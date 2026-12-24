# `uz901` 工具箱使用说明

安装位置：`/usr/bin/uz901`（POSIX sh 脚本，兼容无 math 支持的 busybox ash），配套：
- `/usr/bin/uz901-http`：23KB 静态 musl 小工具，极简 HTTP/1.0 GET，用来读本机 goahead 状态接口（原厂 busybox 没有 wget applet）；
- `/sbin/swapon` + `/sbin/swapoff`：21KB 静态 musl 小工具（原厂 busybox 没编 swapon applet，而 `/etc/rc` 会调用 `swapon /dev/zram0`）；
- `/usr/sbin/wb-uz901.sh`：开机自愈与设置恢复（由 `/usr/sbin/wb-boot.sh` 调用）；
- `/etc/dnsmasq.conf` + `/etc/uz901/hosts.block`：dnsmasq `conf-dir` 接入点与内置去广告列表；
- 运行期状态目录：`/etc_rw/uz901/`（userdata，重启保留）。

登录后可直接用别名 `st`（= `uz901 status`）。

---

## 命令一览

```
uz901 status                 # 系统状态总览
uz901 info                   # 单行摘要
uz901 perf [模式]            # 调频
uz901 led [status|off|on|set <led> <0|1>]
uz901 qos [status|set <下行kbps> <上行kbps>|clear]
uz901 dns [status|on|off|upstream auto|<ip>...|block <域名>|unblock <域名>|reload]
uz901 swap [status|on|off]
uz901 help
```

### 1. `uz901 status` —— 状态总览

输出示例（设备实测）：

```
==== UZ901 状态 ====
运行时间 0天01:19:08   负载 33.04 33.10 32.90
内存 总 21.6M 已用 14.5M 空闲 2.1M 缓存 5.0M
交换 zram0 总 12284K 已用 0K
CPU  ondemand @ 624MHz
存储 / 2816K/2816K(100%)  存储 /mnt/userdata 324K/384K(84%)
基带 网络 Limited Service  信号 无  数据 未连接  IP 无  IMEI 868094071652980
无线 wlan0 up  SSID XY652980  在线客户端 1
局域网 br0 192.168.100.1
广域网 无
LED  wifi_led=none/1 modem_g_led=none/0 modem_r_led=timer/0
QoS 关
DNS 去广告 开(内置6538/自定义0) 上游 自动
```

- 基带信息来自本机 goahead 接口 `/reqproc/proc_get?cmd=imei,network_type,rssi,lte_rsrp,ppp_status,wan_ipaddr,msisdn&multi_data=1`（免登录可读），由 `uz901-http` 请求 `127.0.0.1:80`，超时 4 秒，失败时该行自动省略。
- 在线客户端数来自 `/proc/net/arp`（`br0` 上已解析的非网关条目）。
- 存储只统计 `/` 与 `/mnt/userdata`（该内核 tmpfs 的 `df` 显示 0 块，故不列 `/tmp`）。

### 2. `uz901 perf` —— 调频开关

```
uz901 perf                   # 查看
uz901 perf powersave         # 省电：312MHz
uz901 perf balanced          # 按需（ondemand，默认）
uz901 perf performance       # 性能：624MHz
uz901 perf interactive
uz901 perf conservative
uz901 perf userspace 312     # 手动锁定 312MHz（或 624）
```

- 写入 `/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor`（userspace 模式再写 `scaling_setspeed`）。
- 选择会保存到 `/etc_rw/uz901/perf.conf`，开机由 `wb-uz901.sh` 恢复；删除该文件即回到默认 `ondemand`。

### 3. `uz901 led` —— LED 控制

可控制的 LED：`wifi_led`、`modem_g_led`、`modem_r_led`（另有 `sim_hotswap`、`sim_switch_a_ctrl` 不常用）。

```
uz901 led                    # 查看触发方式与亮度
uz901 led off                # 夜间关灯：全部 trigger=none、brightness=0（保存到 led.conf）
uz901 led on                 # 恢复默认：wifi_led none/1、modem_g_led none/0、modem_r_led timer
uz901 led set wifi_led 0     # 临时设置单个 LED（不持久化）
```

> 内核小坑：对处于 `timer` 触发的 LED 写 `brightness` 会把 trigger 重置为 `none`。所以 `led on` 先写 brightness 再设 `timer`。

### 4. `uz901 qos` —— htb 限速

复用原厂 `/sbin/tc_tbf.sh` 与 nv 键（`tc_enable`、`tc_downlink`、`tc_uplink`、`tc_local`），因此和厂商自己的 QoS 状态一致，WAN 拨号成功后系统还会自动重新套用。

```
uz901 qos                    # 查看 nv 值与 br0 上的 qdisc/class
uz901 qos set 512 128        # 下行 512 kbps，上行 128 kbps
uz901 qos set 0 256          # 下行不限，仅限上行
uz901 qos clear              # 清除（等同 set 0 0）
```

- 单位 kbps，写入 nv 时换算为 bytes/s（`kbps × 1024`，与厂商 Web 的 `tc_downlink/tc_uplink` 单位一致）；
- 下行作用于 `br0`（LAN→客户端方向，经路由到 br0 的包会走 br0 的 qdisc），并保留厂商的“本机 Web 优先通道”`tc_local`（默认 1310720）；
- 上行作用于默认 WAN 接口（`nv get default_wan_rel`），WAN 未连接时先保存，拨号成功后由厂商脚本自动生效；
- 限速期间原厂 fastnat 会被关掉（`/proc/net/fastnat_level=0`），清除后恢复；
- 配置保存到 `/etc_rw/uz901/qos.conf`，开机 5 秒后自动重新应用。

### 5. `uz901 dns` —— 去广告 / 自定义上游 / 自定义屏蔽

原理：

```
/etc/dnsmasq.conf  →  conf-dir=/etc_rw/uz901/dnsmasq.d
                          ├── 10-adblock.conf     (addn-hosts=/etc/uz901/hosts.block)   开/关 = 改名隐藏
                          ├── 20-upstream.conf    (no-resolv + server=...)             自定义上游
                          └── 30-user.conf        (address=/域名/0.0.0.0)              自定义屏蔽
```

- 原厂 dnsmasq 10.0 由 `/sbin/lan.sh`、`/sbin/defwan_set.sh` 以 `dnsmasq -i br0 -r …` 启动，不带 `-C` → 自动读取默认 `/etc/dnsmasq.conf` → 读入我们的 `conf-dir`。厂商重启 dnsmasq 后规则依然生效。
- 修改规则后 `uz901` 会按当前 dnsmasq 的原始命令行（从 `/proc/<pid>/cmdline` 读取）重启它；`conf-dir` 中**以 `.` 开头的文件会被 dnsmasq 忽略**，所以“关闭去广告”就是把 `10-adblock.conf` 改名为 `.10-adblock.conf.off`。
- 内置列表：`/etc/uz901/hosts.block`，由 AdAway 默认列表生成，**6538 个域名**、819 行（每行 `0.0.0.0` + 最多 8 个域名，145KB），dnsmasq 加载后常驻内存约 +560KB（可 `uz901 dns off` 随时关掉省内存）。

```
uz901 dns                    # 查看状态与自定义规则
uz901 dns off                # 关闭去广告并重载
uz901 dns on                 # 开启去广告并重载
uz901 dns block example.com  # 追加 address=/example.com/0.0.0.0（含所有子域名）
uz901 dns unblock example.com
uz901 dns upstream 223.5.5.5 119.29.29.29   # 强制上游（no-resolv + server=）
uz901 dns upstream auto      # 恢复跟随 /etc_rw/resolv.conf
uz901 dns reload             # 仅重载 dnsmasq（不改规则）
```

实测效果（从 PC 直接查询设备 53 端口）：

| 查询 | 开启去广告 | 关闭去广告 |
|---|---|---|
| `doubleclick.net` | `0.0.0.0` | REFUSED（无上游时）|
| `analytics.163.com` | `0.0.0.0` | REFUSED |
| `ads.example.com`（`dns block` 后）| `0.0.0.0`（含 `x.ads.example.com`）| — |

> 注意：去广告用的是 `addn-hosts`（精确主机名），不会像 `address=/163.com/0.0.0.0` 那样把整个主域（如 `www.163.com`）封掉。

### 6. `uz901 swap` —— zram 交换分区

```
uz901 swap                   # 查看 /dev/zram0 是否启用及用量
uz901 swap on                # 手动启用（mkswap + swapon）
uz901 swap off               # 关闭
```

开机流程：`/etc/rc`（原厂，不可改）里已有

```sh
echo 80 > /proc/sys/vm/swappiness
echo 12582912 > /sys/block/zram0/disksize
mkswap /dev/zram0
swapon /dev/zram0
```

之前 `swapon` 找不到（busybox 未编该 applet）所以一直是 0；镜像里放入 `/sbin/swapon` 后开机即自动生效，实测 `/proc/swaps`：

```
Filename        Type      Size   Used Priority
/dev/zram0      partition 12284  0    -1
```

---

## 开机流程与持久化

```
/etc/inittab
  ::sysinit:/etc/rc                 (原厂，SHA256 校验，不可改)
  ::respawn:/usr/sbin/wb-boot.sh    (我们的钩子)
  ::respawn:-/bin/login
        │
        ├─ wb-uz901.sh prep        同步：创建 /etc_rw/uz901/dnsmasq.d 与默认 10-adblock.conf
        ├─ wb-pw-sync.sh           (已有)
        ├─ wbssh-start.sh          (已有)
        ├─ /etc_rw/rc.local        (可选用户脚本)
        └─ wb-uz901.sh boot &      后台：恢复 perf.conf / led.conf → 等 dnsmasq 起来后 reload
                                         → 恢复 qos.conf（等 5 秒）
```

`/etc_rw/uz901/` 下的文件：

| 文件 | 作用 |
|---|---|
| `perf.conf` | 保存的调频模式，如 `performance` 或 `userspace 312` |
| `led.conf` | `on` / `off` |
| `qos.conf` | `下行kbps 上行kbps` |
| `dnsmasq.d/10-adblock.conf` | 存在=去广告开；改名 `.10-adblock.conf.off`=关 |
| `dnsmasq.d/20-upstream.conf` | 自定义上游（`no-resolv` + `server=`） |
| `dnsmasq.d/30-user.conf` | 自定义屏蔽（`address=/域名/0.0.0.0`） |

## 开发注意（踩过的坑）

1. 本机 busybox 的 `ash` **没有 math 支持**：`$(( ))` 会直接报 `you disabled math support for $((arith)) syntax`，脚本里全部改用 `expr`。
2. busybox 没有 `tail`、`which`、`pidof`、`wget`、`setsid`、`seq`；找进程用 `ps | awk '$4 ~ "(^|/)dnsmasq$"'`（不要用 `ps | grep dnsmasq`，会匹配到 `sh -c` 自身）。
3. `df -k /tmp` 在该内核对 tmpfs 返回 0 块。
4. 向 `timer` 触发的 LED 写 brightness 会清掉 trigger。
5. dnsmasq 的 `conf-dir` 指向不存在的目录会**启动失败退出（rc=3）**，所以 `wb-uz901.sh prep` 必须尽早建目录，boot 阶段还会兜底重启/补启动 dnsmasq。
6. goahead 的 `proc_get` 响应头换行不统一（`\r\n\r\n` 与 `\n\n` 都可能），`uz901-http` 两种都识别。

---

## Web 工具页（后台「工具」标签）

自建单页后台新增了 **工具** 标签页，状态页也多了「系统资源」卡片（运行时间 / 负载 / 内存 / zram 交换 / CPU 调频 / 存储）。所有能力与 `uz901` 命令等价：

| 页面卡片 | 功能 | 对应命令 |
|---|---|---|
| 性能与调频 | 省电 312 / 均衡 ondemand / 性能 624 / 锁定 312 / 锁定 624 | `uz901 perf ...` |
| LED 指示灯 | 每个 LED 单独亮/灭，全部关闭，恢复默认 | `uz901 led ...` |
| 流量限速（QoS） | 下行/上行 kbps 应用与清除，显示 htb 是否生效 | `uz901 qos ...` |
| DNS 去广告 | 开/关、内置 6538 条计数、自定义屏蔽域名增删、上游自动/自定义 | `uz901 dns ...` |
| 交换空间（zram） | 启用/关闭、已用/总量 | `uz901 swap ...` |

### 后端：`uz901d`（端口 8080）

原厂 goahead 虽然带了 CGI 路径（`/etc_ro/cgi-bin`），但实测 `/cgi-bin/*.cgi` 请求直接断连（`Remote end closed connection`），无法使用；因此新增一个 67KB 的静态小服务 `uz901d`（`src/uz901d.c`，zig musl 编译）：

- 监听 `0.0.0.0:8080`，`fork` 处理每个连接，HTTP/1.0 + CORS（回显 Origin，支持 `OPTIONS` 预检）。
- **只通过 `execv("/usr/bin/uz901", argv)` 调用**，参数在 C 层白名单校验（模式枚举、数字、IPv4、域名 `[A-Za-z0-9_.-]{1,253}`、LED 名枚举），不存在 shell 拼接。
- 状态由 `uz901 state` 输出单行 JSON，`uz901d` 原样转发；动作返回 `{"ok":bool,"rc":int,"out":"..."}`。
- 认证：`/etc_rw/uz901/api.pw` 存 `md5(口令)` 十六进制（默认 `12345678`，由 `wb-uz901.sh prep` 首次生成），登录 `POST /api/login`（`password=base64(口令)`）返回 token，之后请求带 `X-UZ901-Auth: <token>`。
  - 在 Web「设置」页修改登录密码且当前已通过工具页验证时，会自动调用 `/api/webpass` 同步工具口令；也可 SSH 执行 `uz901 webpass <新密码>` 单独修改。
- 启动：`wb-boot.sh` 里 `( while true; do /usr/bin/uz901d; sleep 1; done ) &` 异常退出自动拉起。

| 接口 | 方法 | 参数 | 说明 |
|---|---|---|---|
| `/api/login` | POST | `password=b64` | 返回 `{ok,token}` |
| `/api/state` | GET | — | 返回完整状态 JSON |
| `/api/perf` | POST | `mode=powersave\|balanced\|performance\|interactive\|conservative\|userspace`，`userspace` 时 `speed=312\|624` | 调频 |
| `/api/led` | POST | `action=on\|off` 或 `action=set&led=<名字>&value=0\|1` | LED |
| `/api/qos` | POST | `action=set&down=<kbps>&up=<kbps>` 或 `action=clear` | 限速 |
| `/api/dns` | POST | `action=on\|off\|reload\|upstream_auto\|upstream_set&servers=ip,ip\|block&domain=x\|unblock&domain=x` | DNS |
| `/api/swap` | POST | `action=on\|off` | zram |
| `/api/webpass` | POST | `password=b64`（需已认证） | 修改工具口令并返回新 token |

`/api/state` 返回结构（字段含义见名）：

```json
{"perf":{"governor":"ondemand","cur_mhz":312,"avail":[624,312],"set_speed":"<unsupported>"},
 "leds":[{"name":"wifi_led","trigger":"none","brightness":1}, ...],"led_mode":"on",
 "qos":{"enabled":0,"down_kbps":0,"up_kbps":0,"down_bytes":"","up_bytes":"","htb":0},
 "dns":{"adblock":1,"builtin":6538,"blocked":[],"upstream_mode":"auto","upstreams":[],"running":1,"pid":1171},
 "swap":{"active":1,"total_kb":12284,"used_kb":92},
 "sys":{"uptime":984,"load1":"33.11","load5":"31.86","load15":"21.59","mem_total":22116,"mem_used":14632,"mem_free":2360,"mem_cache":5124,"root_used":2816,"root_total":2816,"ud_used":320,"ud_total":384}}
```

### 新增踩坑

7. `uz901d` 主进程若把 `SIGCHLD` 设为 `SIG_IGN`，子进程里 `waitpid()` 会返回 `ECHILD` 拿不到 `uz901` 退出码 → 在 `handle()` 开头恢复 `signal(SIGCHLD, SIG_DFL)`。
8. 设备 busybox 的 `printf` 内置命令在输出成功后仍返回 1，所以 `/api/state` 只检查输出是否以 `{` 开头，不依赖退出码。
9. 设备上没有 SFTP（dropbear 未带 sftp-server），上传二进制要直接 `cat > file` 写字节流，不能用文本编码中转。
10. 调试时可用 `mount --bind` 把 `/tmp` 下的新 `index.html`/`uz901` 临时覆盖 `/etc_ro/web/index.html`、`/usr/bin/uz901`，无需刷机即可验证；测完 `umount` 即可。
