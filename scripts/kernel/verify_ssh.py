#!/usr/bin/env python3
"""Wait for the device to cold-boot the new kernel (dbg32, CONFIG_ARM_THUMB=y)
and verify SSH (dropbear on 22) survives connections, session exits and
concurrent sessions."""
import socket, sys, time
import paramiko

HOST, USER, PWD = "192.168.100.1", "admin", "12345678"
T0 = time.time()
def log(s): print("[%7.1f] %s" % (time.time() - T0, s), flush=True)

def port_open(port, to=1.5):
    s = socket.socket(); s.settimeout(to)
    try:
        s.connect((HOST, port)); return True
    except Exception:
        return False
    finally:
        s.close()

def conn(port=22, to=5, tries=12):
    last = None
    for i in range(tries):
        c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(HOST, port, USER, PWD, timeout=to, banner_timeout=to,
                      auth_timeout=to, allow_agent=False, look_for_keys=False)
            return c
        except Exception as e:
            last = e
            try: c.close()
            except Exception: pass
            time.sleep(0.5)
    raise last

def run(c, cmd, timeout=15):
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

def sh(cmd, port=22, timeout=15):
    c = conn(port)
    try:
        return run(c, cmd, timeout)
    finally:
        try: c.close()
        except Exception: pass

# 1) wait for boot
log("waiting for port 22 (cold boot of dbg32)...")
deadline = time.time() + 3600
while time.time() < deadline:
    if port_open(22, 1.0):
        break
    time.sleep(1.5)
else:
    log("TIMEOUT"); sys.exit(2)
log("port 22 open; waiting 12s for boot to settle")
time.sleep(12)

# 2) identity
try:
    out = sh("uname -a; echo ---; cat /proc/uptime; echo ---; cat /proc/version; echo ---; cat /proc/sys/kernel/core_pattern; echo ---; ls /tmp | head -20; echo ---; ps w | grep -c dropbear")
    log("identity:/n" + out)
except Exception as e:
    log("identity failed: %r" % e)

# 3) repeated connect/disconnect (each connection makes dropbear fork a session child -> SIGCHLD in listener)
ok = 0
fails = []
for i in range(12):
    try:
        c = conn(22, tries=6)
        o = run(c, "echo up=$(cut -d' ' -f1 /proc/uptime) pid=$$; ps w | grep dropbear | head -5")
        c.close()
        ok += 1
        if i in (0, 5, 11):
            log("conn %d: %s" % (i + 1, " | ".join(x.strip() for x in o.strip().splitlines())))
    except Exception as e:
        fails.append((i, repr(e)))
        log("conn %d FAILED: %r" % (i + 1, e))
    time.sleep(1.0)
log("repeated connections: %d/12 ok, fails=%s" % (ok, fails))

# 4) long session while listener must stay alive; then session exits (SIGCHLD to listener)
log("long session test: open session that sleeps 20s")
c = conn(22, tries=6)
ch = c.get_transport().open_session(); ch.settimeout(40)
ch.exec_command("sleep 20; echo LONG_DONE; ps w | grep dropbear")
time.sleep(3)
try:
    out2 = sh("echo listener_check; ps w | grep dropbear | head -8; ls /etc_rw/.dbx2.exit 2>/dev/null && wc -l /etc_rw/.dbx2.exit")
    log("during long session:/n" + out2)
except Exception as e:
    log("during long session check failed: %r" % e)
o = b""
while True:
    try: d = ch.recv(4096)
    except Exception: break
    if not d: break
    o += d
log("long session output: " + o.decode("utf-8", "replace").strip().replace("\n", " | "))
c.close()
time.sleep(2)

# 5) after session exit: listener must still be alive and accepting
for i in range(5):
    try:
        c = conn(22, tries=6)
        o = run(c, "echo after_long_ok_%d up=$(cut -d' ' -f1 /proc/uptime); ps w | grep dropbear | head -8" % i)
        c.close()
        log("post-long conn %d: %s" % (i + 1, o.strip().replace("\n", " | ")))
    except Exception as e:
        log("post-long conn %d FAILED: %r" % (i + 1, e))
    time.sleep(1.5)

# 6) concurrency: 4 simultaneous connections
import concurrent.futures
def one(k):
    try:
        c = conn(22, tries=8)
        o = run(c, "sleep 3; echo conc_%d_ok" % k)
        c.close()
        return "conc_%d: %s" % (k, o.strip())
    except Exception as e:
        return "conc_%d FAILED %r" % (k, e)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
    for r in ex.map(one, range(4)):
        log(r)

log("final: " + sh("cat /proc/uptime; ps w | grep dropbear | head -8; ls /tmp | grep -c core; echo cores_done").strip().replace("\n", " | "))
log("VERIFY DONE")
