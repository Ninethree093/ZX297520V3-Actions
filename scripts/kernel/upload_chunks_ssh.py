#!/usr/bin/env python3
"""Upload the dbg32 bypass chunks to /mnt/imagefs over port 3333.

The dbg31 kernel crashes dropbear on SIGCHLD, so each SSH connection can only
reliably run ONE command; /etc_rw/rc.local respawns a listener on 3333 every
second.  One connection per file, then md5sum verification, retry on mismatch.
"""
import hashlib, os, socket, sys, time
import paramiko

HOST, USER, PWD, PORT = "192.168.100.1", "admin", "12345678", 3333
BYP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bypass")
MNT = "/mnt/imagefs"
T0 = time.time()

def log(s): print("[%6.1f] %s" % (time.time() - T0, s), flush=True)

def md5(b): return hashlib.md5(b).hexdigest()

def connect(to=5, tries=30):
    last = None
    for i in range(tries):
        c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(HOST, PORT, USER, PWD, timeout=to, banner_timeout=to,
                      auth_timeout=to, allow_agent=False, look_for_keys=False)
            return c
        except Exception as e:
            last = e
            try: c.close()
            except Exception: pass
            time.sleep(0.35)
    raise last

def run_cmd(cmd, timeout=15):
    c = connect()
    try:
        ch = c.get_transport().open_session(); ch.settimeout(timeout)
        ch.exec_command(cmd)
        o = b""
        while True:
            try: d = ch.recv(65536)
            except Exception: break
            if not d: break
            o += d
        try: ch.close()
        except Exception: pass
        return o.decode("utf-8", "replace")
    finally:
        try: c.close()
        except Exception: pass

def put_file(name, data, timeout=40):
    c = connect()
    try:
        ch = c.get_transport().open_session(); ch.settimeout(timeout)
        ch.exec_command("cat > %s/%s" % (MNT, name))
        ch.sendall(data)
        ch.shutdown_write()
        o = b""
        while True:
            try: d = ch.recv(4096)
            except Exception: break
            if not d: break
            o += d
        try: ch.close()
        except Exception: pass
        return o.decode("utf-8", "replace")
    finally:
        try: c.close()
        except Exception: pass

def main():
    log("disable core dumps + remount rw: " + run_cmd(
        "echo /dev/null > /proc/sys/kernel/core_pattern; rm -f /tmp/core.*; "
        "mount -o remount,rw %s; echo R=$(grep imagefs /proc/mounts | cut -d' ' -f4); "
        "ls %s | wc -l; df /tmp | tail -1" % (MNT, MNT)).strip().replace("\n", " | "))

    files = ["cpuap_00.lzma"] + ["kern_%02d.lzma" % i for i in range(20)]
    pending = {n: open(os.path.join(BYP, n), "rb").read() for n in files}
    log("to upload: %d files, %d bytes" % (len(pending), sum(len(v) for v in pending.values())))

    for rnd in range(4):
        for n in list(pending.keys()):
            for attempt in range(5):
                try:
                    out = put_file(n, pending[n])
                    break
                except Exception as e:
                    out = "EXC %r" % e
                    time.sleep(0.5)
            log("put %s (%d B) attempt %d: %s" % (n, len(pending[n]), attempt + 1, out.strip()[:60]))
        # verify
        time.sleep(0.5)
        names = " ".join("%s/%s" % (MNT, n) for n in pending)
        try:
            out = run_cmd("md5sum %s" % names, timeout=30)
        except Exception as e:
            out = ""
            log("verify exc %r" % e)
        got = {}
        for line in out.splitlines():
            p = line.split()
            if len(p) == 2:
                got[os.path.basename(p[1])] = p[0]
        bad = [n for n in pending if got.get(n) != md5(pending[n])]
        log("round %d: verify %d/%d ok, bad=%s" % (rnd + 1, len(pending) - len(bad), len(pending), bad))
        if not bad:
            break
        pending = {n: pending[n] for n in bad}
    else:
        log("FAILED to upload all files"); sys.exit(1)

    out = run_cmd("sync; ls -l %s | head -40; echo ---; df | grep imagefs" % MNT)
    log("final listing:/n" + out)

if __name__ == "__main__":
    main()
