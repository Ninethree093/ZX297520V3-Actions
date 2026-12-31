#!/usr/bin/env python3
"""Switch /mnt/imagefs back to the stock kernel chunks (cpuap_00..22.lzma).

Removes the bypass chunks (cpuap_00.lzma 428B + kern_00..19.lzma), uploads the
23 stock chunks from ./imagefs_backup over SSH, verifies md5 on device, syncs
and remounts read-only.  After this, cold-boot (unplug/replug USB) boots the
stock 3.4.110-rt140 kernel (4G/AT/LED restored).
"""
import hashlib, os, sys, time
import paramiko

HOST, USER, PWD, PORT = "192.168.100.1", "admin", "12345678", 22
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "imagefs_backup")
MNT = "/mnt/imagefs"
T0 = time.time()


def log(s):
    print("[%6.1f] %s" % (time.time() - T0, s), flush=True)


def md5(b):
    return hashlib.md5(b).hexdigest()


def connect(to=8, tries=12):
    last = None
    for _ in range(tries):
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(HOST, PORT, USER, PWD, timeout=to, banner_timeout=to,
                      auth_timeout=to, allow_agent=False, look_for_keys=False)
            return c
        except Exception as e:
            last = e
            try:
                c.close()
            except Exception:
                pass
            time.sleep(1.0)
    raise last


def run(c, cmd, t=30):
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


def put(c, name, data, t=90):
    ch = c.get_transport().open_session()
    ch.settimeout(t)
    ch.exec_command("cat > %s/%s" % (MNT, name))
    ch.sendall(data)
    ch.shutdown_write()
    o = b""
    while True:
        try:
            d = ch.recv(4096)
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
    files = ["cpuap_%02d.lzma" % i for i in range(23)]
    data = {}
    for f in files:
        p = os.path.join(SRC, f)
        if not os.path.exists(p):
            print("MISSING local backup:", p)
            return 2
        data[f] = open(p, "rb").read()
    total = sum(len(v) for v in data.values())
    log("local backup: %d files, %d bytes" % (len(files), total))

    c = connect()
    log("connected: " + run(c, "uname -a").strip())
    log("prep: " + run(
        c, "mount -o remount,rw %s; rm -f %s/cpuap_*.lzma %s/kern_*.lzma; sync; "
           "echo files=$(ls %s | wc -l); df -k %s | tail -1" % (MNT, MNT, MNT, MNT, MNT)
    ).strip().replace("\n", " | "))

    for i, f in enumerate(files):
        ok = False
        for attempt in range(3):
            try:
                out = put(c, f, data[f])
                log("put %s %d B%s" % (f, len(data[f]), (" " + out.strip()) if out.strip() else ""))
                ok = True
                break
            except Exception as e:
                log("put %s FAIL %r (retry)" % (f, e))
                try:
                    c.close()
                except Exception:
                    pass
                c = connect()
        if not ok:
            print("GIVE UP at", f)
            return 3

    # verify md5 on device
    out = run(c, "md5sum %s/cpuap_*.lzma" % MNT, t=60)
    dev = {}
    for line in out.strip().splitlines():
        parts = line.split()
        if len(parts) == 2:
            dev[os.path.basename(parts[1])] = parts[0]
    bad = []
    for f in files:
        if dev.get(f) != md5(data[f]):
            bad.append((f, md5(data[f]), dev.get(f)))
    log("md5 verify: %d/%d ok" % (len(files) - len(bad), len(files)))
    for b in bad:
        log("  MISMATCH %s local=%s dev=%s" % b)

    tail = run(c, "sync; ls %s | tr '\\n' ' '; echo; ls %s/kern_*.lzma 2>/dev/null | wc -l; "
                  "df -k %s | tail -1; mount -o remount,ro %s; grep imagefs /proc/mounts"
               % (MNT, MNT, MNT, MNT))
    log("final: " + tail.strip().replace("\n", " | "))
    c.close()
    if bad:
        print("FAILED: md5 mismatch, do NOT reboot; rerun after fixing.")
        return 4
    print("OK: imagefs now holds stock chunks. Cold-boot the device (unplug/replug USB) to boot the stock kernel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
