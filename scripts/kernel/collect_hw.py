#!/usr/bin/env python3
"""Collect the UZ901 hardware dossier from the running STOCK kernel (read-only).

Saves each command's output into ./hw_stock/<name>.txt and prints a short index.
"""
import os, sys, time
import paramiko

HOST, USER, PWD, PORT = "192.168.100.1", "admin", "12345678", 22
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hw_stock")
os.makedirs(OUT, exist_ok=True)

CMDS = {
    "uname": "uname -a; cat /proc/version; cat /proc/cmdline",
    "cpuinfo": "cat /proc/cpuinfo",
    "meminfo": "cat /proc/meminfo",
    "iomem": "cat /proc/iomem",
    "interrupts": "cat /proc/interrupts",
    "devices": "cat /proc/devices; echo ---; cat /proc/misc",
    "mtd": "cat /proc/mtd; echo ---; for i in 0 1 2 3 4 5; do echo mtd$i: $(cat /sys/class/mtd/mtd$i/name 2>/dev/null) size=$(cat /sys/class/mtd/mtd$i/size 2>/dev/null) erasesize=$(cat /sys/class/mtd/mtd$i/erasesize 2>/dev/null) type=$(cat /sys/class/mtd/mtd$i/type 2>/dev/null); done",
    "mounts": "cat /proc/mounts; echo ---; cat /proc/filesystems",
    "platform_devices": "ls /sys/bus/platform/devices | tr '\\n' ' '; echo; echo ---; ls /sys/bus/platform/drivers | tr '\\n' ' '",
    "platform_uevent": "for p in /sys/bus/platform/devices/*; do echo \"== $(basename $p)\"; cat $p/uevent 2>/dev/null | tr '\\n' ' '; echo; done",
    "i2c": "ls /sys/bus/i2c/devices 2>&1 | tr '\\n' ' '; echo; for d in /sys/bus/i2c/devices/*; do echo \"== $(basename $d) name=$(cat $d/name 2>/dev/null) driver=$(basename $(readlink $d/driver 2>/dev/null)) uevent=$(cat $d/uevent 2>/dev/null | tr '\\n' ' ')\"; done; echo ---; ls /sys/bus/i2c/drivers | tr '\\n' ' '",
    "spi": "ls /sys/bus/spi/devices 2>&1 | tr '\\n' ' '; echo; for d in /sys/bus/spi/devices/*; do echo \"== $(basename $d) $(cat $d/uevent 2>/dev/null | tr '\\n' ' ') driver=$(basename $(readlink $d/driver 2>/dev/null))\"; done; echo ---; ls /sys/bus/spi/drivers | tr '\\n' ' '",
    "mmc_sdio": "ls /sys/bus/mmc/devices 2>&1 | tr '\\n' ' '; echo; for d in /sys/bus/sdio/devices/*; do echo \"== $(basename $d) $(cat $d/uevent 2>/dev/null | tr '\\n' ' ') driver=$(basename $(readlink $d/driver 2>/dev/null))\"; done; echo ---; ls /sys/bus/sdio/drivers 2>&1 | tr '\\n' ' '",
    "gpio": "cat /sys/kernel/debug/gpio 2>&1 | head -150; echo ---; ls /sys/class/gpio 2>&1 | tr '\\n' ' '",
    "pinctrl": "ls /sys/kernel/debug/pinctrl 2>&1 | tr '\\n' ' '; echo; for d in /sys/kernel/debug/pinctrl/*; do echo \"== $d\"; ls $d 2>/dev/null | tr '\\n' ' '; echo; done",
    "clk": "ls /sys/kernel/debug/clk 2>&1 | tr '\\n' ' '; echo; cat /sys/kernel/debug/clk/clk_summary 2>&1 | head -120",
    "regulator": "ls /sys/class/regulator 2>&1 | tr '\\n' ' '; echo; for d in /sys/class/regulator/*; do echo \"$(basename $d) name=$(cat $d/name 2>/dev/null) state=$(cat $d/state 2>/dev/null) type=$(cat $d/type 2>/dev/null) num_users=$(cat $d/num_users 2>/dev/null) microvolts=$(cat $d/microvolts 2>/dev/null)\"; done; echo ---; cat /sys/kernel/debug/regulator/regulator_summary 2>&1 | head -80",
    "leds": "for d in /sys/class/leds/*; do echo \"== $(basename $d)\"; cat $d/trigger 2>/dev/null; echo; cat $d/max_brightness 2>/dev/null; echo; ls $d | tr '\\n' ' '; echo; readlink $d/device 2>/dev/null; done",
    "input": "cat /proc/bus/input/devices",
    "rtc": "ls /sys/class/rtc/rtc0 2>&1 | tr '\\n' ' '; echo; cat /sys/class/rtc/rtc0/name 2>&1; cat /sys/class/rtc/rtc0/device/uevent 2>&1",
    "power": "ls /sys/class/power_supply 2>&1 | tr '\\n' ' '; echo; for d in /sys/class/power_supply/*; do echo \"== $(basename $d)\"; for f in $d/*; do echo \"$(basename $f)=$(cat $f 2>/dev/null | head -1)\"; done; done",
    "android_usb": "ls /sys/class/android_usb/android0 2>&1 | tr '\\n' ' '; echo; for f in state functions enable vendor_id product_id; do echo \"$f=$(cat /sys/class/android_usb/android0/$f 2>/dev/null)\"; done",
    "net": "ls /sys/class/net | tr '\\n' ' '; echo; for n in br0 wlan0 usblan0 wan1 lo; do echo \"== $n $(cat /sys/class/net/$n/address 2>/dev/null) type=$(cat /sys/class/net/$n/type 2>/dev/null) oper=$(cat /sys/class/net/$n/operstate 2>/dev/null)\"; done",
    "wifi": "cat /proc/net/wireless 2>&1; echo ---; ls /sys/class/ieee80211 2>&1 | tr '\\n' ' '; echo; ls /sys/class/net/wlan0 2>&1 | tr '\\n' ' '",
    "tty": "ls /sys/class/tty | tr '\\n' ' '; echo; cat /proc/tty/driver/serial 2>&1",
    "debugfs": "ls /sys/kernel/debug 2>&1 | tr '\\n' ' '; echo; echo ---; ls /sys/kernel/debug/regmap 2>&1 | tr '\\n' ' '; echo; ls /sys/kernel/debug/mmc0 2>&1 | tr '\\n' ' '",
    "modules": "ls /sys/module | tr '\\n' ' '",
    "dt": "ls /proc/device-tree 2>&1 | head; ls /sys/firmware/devicetree 2>&1 | head; ls /sys/firmware 2>&1",
    "at": "ls -l /dev/at_ps /dev/cpnv /dev/rpm0 /dev/rpm1 /dev/ttyS* /dev/ttyUSB* 2>&1; echo ---; ls /sys/module/zx_at 2>&1 | tr '\\n' ' '",
    "kallsyms": "head -3 /proc/kallsyms 2>&1; wc -l /proc/kallsyms 2>&1",
    "dmesg": "dmesg 2>&1 | head -60; echo ---; dmesg 2>&1 | wc -l",
    "rootfs_hash": "md5sum /bin/busybox /etc/rc /sbin/zte_ufi 2>&1",
    "ps": "ps w",
    "uz901_status": "uz901 status 2>&1 | head -25",
    "reservedmem": "cat /proc/device-tree/reserved-memory 2>&1 | head; ls /sys/kernel/debug/memblock 2>&1; cat /sys/kernel/debug/memblock/reserved 2>&1 | head -40",
}


def run(c, cmd, t=25):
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
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, PORT, USER, PWD, timeout=8, allow_agent=False, look_for_keys=False)
    names = sys.argv[1:] or list(CMDS.keys())
    for name in names:
        cmd = CMDS[name]
        try:
            out = run(c, cmd)
        except Exception as e:
            out = "ERR %r" % (e,)
        p = os.path.join(OUT, name + ".txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(out)
        print("%-18s %6d B  %s" % (name, len(out), p))
    c.close()


if __name__ == "__main__":
    main()
