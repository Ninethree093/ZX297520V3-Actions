#!/bin/sh
# UZ901 开机自愈与设置恢复（由 wb-boot.sh 调用：prep 同步执行，boot 后台执行）
STATE=/etc_rw/uz901
DNSDIR=$STATE/dnsmasq.d
ADBLOCK_SRC=/etc/uz901/hosts.block
ADBLOCK_CONF=$DNSDIR/10-adblock.conf
ADBLOCK_OFF=$DNSDIR/.10-adblock.conf.off
dns_running() { ps | awk '$4 ~ "(^|/)dnsmasq$" {f=1} END{exit f?0:1}'; }

prep() {
    mkdir -p "$STATE" "$DNSDIR" 2>/dev/null
    # 首次创建默认去广告开关文件（文件存在=开启；.10-adblock.conf.off 存在=关闭）
    if [ ! -f "$ADBLOCK_CONF" ] && [ ! -f "$ADBLOCK_OFF" ]; then
        printf 'addn-hosts=%s\n' "$ADBLOCK_SRC" > "$ADBLOCK_CONF"
    fi
    # Web 工具页接口口令（md5(密码)，默认 12345678；用 uz901 webpass 修改）
    if [ ! -f "$STATE/api.pw" ]; then
        printf '12345678' | md5sum | cut -d' ' -f1 > "$STATE/api.pw"
    fi
}

boot() {
    # 1) 恢复调频设置
    if [ -f "$STATE/perf.conf" ]; then
        /usr/bin/uz901 perf $(cat "$STATE/perf.conf") >/dev/null 2>&1
    fi
    # 2) 恢复 LED 设置
    if [ -f "$STATE/led.conf" ]; then
        /usr/bin/uz901 led $(cat "$STATE/led.conf") >/dev/null 2>&1
    fi
    # 3) 等 dnsmasq 起来后按 /etc/dnsmasq.conf 的 conf-dir 重载一次
    i=0
    while [ $i -lt 15 ]; do
        if dns_running; then
            break
        fi
        sleep 1
        i=$(expr $i + 1)
    done
    if [ -f /etc/dnsmasq.conf ]; then
        if dns_running; then
            /usr/bin/uz901 dns reload >/dev/null 2>&1
        else
            # 若 dnsmasq 尚未被拉起（首次启动 conf-dir 未就绪导致退出），补启动一次
            /bin/dnsmasq -i br0 -r /etc_rw/resolv.conf >/dev/null 2>&1
        fi
    fi
    # 4) 恢复 QoS（等接口就绪后应用）
    if [ -f "$STATE/qos.conf" ]; then
        set -- $(cat "$STATE/qos.conf")
        sleep 5
        /usr/bin/uz901 qos set "$1" "$2" >/dev/null 2>&1
    fi
}

case "${1:-all}" in
    prep) prep ;;
    boot) boot ;;
    *) prep; boot ;;
esac
