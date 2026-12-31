#!/usr/bin/env python3
"""Wait for the device to come back on SSH and verify the stock kernel is running
with 4G/AT/LED restored.  Usage: verify_stock.py [wait_seconds]"""
import sys, time
import paramiko

HOST, USER, PWD, PORT = "192.168.100.1", "admin", "12345678", 22
WAIT = float(sys.argv[1]) if len(sys.argv) > 1 else 180
T0 = time.time()


def log(s):
    print("[%6.1f] %s" % (time.time() - T0, s), flush=True)


def connect(to=6):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, PORT, USER, PWD, timeout=to, banner_timeout=to, auth_timeout=to,
              allow_agent=False, look_for_keys=False)
    return c


def run(c, cmd, t=20):
    ch = c.get_transport().open_session()
    ch.settimeout(t)
    ch.exec_command(cmd)
    o = b""
    while True:
        try:
            d = ch.recv(65536)
        except Exception:
            break
        if not d:
            break
        o += d
    try:
        ch.close()
    except Exception:
        pass
    return o.decode("utf-8", "replace")


def main():
    c = None
    while time.time() - T0 < WAIT:
        try:
            c = connect()
            break
        except Exception as e:
            log("waiting: %r" % (e,))
            time.sleep(3)
    if c is None:
        log("TIMEOUT: device not reachable in %.0fs" % WAIT)
        return 1
    log("connected")
    cmds = [
        ("uname", "uname -a"),
        ("uptime", "cat /proc/uptime"),
        ("mtd", "cat /proc/mtd"),
        ("leds", "ls /sys/class/leds 2>&1 | tr '\\n' ' '; echo"),
        ("procs", "ps w | grep -E 'zte_ufi|at_server|hostapd|goahead|dnsmasq|udhcpd|dropbear' | grep -v grep"),
        ("devs", "ls -l /dev/at_ps /dev/cpnv /dev/rpm0 /dev/tun 2>&1"),
        ("net", "ifconfig 2>/dev/null | grep -E '^[a-z]|inet addr' | head -30"),
        ("uz901", "uz901 status 2>&1 | head -25"),
        ("dmesg", "dmesg | grep -i -E 'cpko|led|zx234290|verify_app|imagefs|4G|sim' | tail -20"),
        ("imagefs", "ls /mnt/imagefs | tr '\\n' ' '; echo; ls /mnt/imagefs/kern_*.lzma 2>/dev/null | wc -l"),
    ]
    for name, cmd in cmds:
        print("=" * 12, name, "=" * 12)
        try:
            print(run(c, cmd).rstrip())
        except Exception as e:
            print("ERR", repr(e))
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
