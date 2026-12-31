#!/usr/bin/env python3
"""Read-only end-to-end regression on the device (stock-rootfs + dbg32 kernel)."""
import paramiko
HOST, USER, PWD = "192.168.100.1", "admin", "12345678"
c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PWD, timeout=6, banner_timeout=6, auth_timeout=6, allow_agent=False, look_for_keys=False)
def run(cmd, t=25):
    ch = c.get_transport().open_session(); ch.settimeout(t); ch.exec_command(cmd)
    o=b""
    while True:
        d=ch.recv(65536)
        if not d: break
        o+=d
    return o.decode("utf-8","replace")
def sec(title, cmd):
    print("="*20, title, "="*20); print(run(cmd).strip())

sec("kernel", "uname -a; cat /proc/uptime; cat /proc/loadavg")
sec("mem", "grep -E 'MemTotal|MemFree|SwapTotal|SwapFree' /proc/meminfo; cat /proc/swaps")
sec("df", "df | grep -E 'mtd|tmpfs'")
sec("uz901 status", "uz901 status")
sec("uz901 perf", "uz901 perf 2>&1 | head -5")
sec("uz901 qos", "uz901 qos 2>&1 | head -8")
sec("uz901 dns", "uz901 dns 2>&1 | head -12")
sec("uz901 swap", "uz901 swap 2>&1 | head -6")
sec("uz901 led", "uz901 led 2>&1 | head -6")
sec("processes", "ps w | grep -E 'dropbear|uz901d|goahead|hostapd|udhcpd|dnsmasq|zte_ufi|zte_log|wpa_supp|monitor|adbd|pppd' | grep -v grep")
sec("watchdog thread", "ps w | grep -E 'zx_wdt|kworker' | head -5; ls /sys/module | grep -i -E 'watchdog|zx' | head")
sec("web 80", "wget -q -O /dev/null -w 'index=%{http_code} size=%{size_download}\\n' http://127.0.0.1/index.html")
sec("api 8080", "wget -q -O - 'http://127.0.0.1:8080/api/state?t=0' 2>&1 | head -c 200; echo")
sec("wifi", "cat /proc/net/wireless 2>/dev/null | head -5; ls /sys/class/net; iwconfig 2>/dev/null | head -8")
sec("iptables", "iptables -L -n 2>/dev/null | head -20; iptables -t mangle -L -n 2>/dev/null | head -10")
sec("dropbear listener", "cat /var/run/dropbear.pid; ls -l /etc/dropbear/; wc -c /etc/dropbear/*")
sec("misc", "ls /tmp; ls /etc_rw | head -20; cat /proc/sys/kernel/core_pattern")
c.close()
