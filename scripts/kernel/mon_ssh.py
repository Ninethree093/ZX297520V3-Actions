#!/usr/bin/env python3
"""8-minute post-fix stability monitor: every 20s connect to SSH 22, record
uptime, dropbear listener PID, free memory, /tmp core count."""
import time, paramiko
HOST, USER, PWD = "192.168.100.1", "admin", "12345678"
T0 = time.time()
def log(s): print("[%7.1f] %s" % (time.time() - T0, s), flush=True)
def conn():
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, USER, PWD, timeout=6, banner_timeout=6, auth_timeout=6, allow_agent=False, look_for_keys=False)
    return c
def run(c, cmd, t=15):
    ch = c.get_transport().open_session(); ch.settimeout(t); ch.exec_command(cmd)
    o=b""
    while True:
        d=ch.recv(65536)
        if not d: break
        o+=d
    return o.decode("utf-8","replace")
ok=0; fails=0; pids=set()
end = time.time() + 480
i=0
while time.time() < end:
    i+=1
    try:
        c = conn()
        o = run(c, "cut -d' ' -f1 /proc/uptime; grep MemFree /proc/meminfo; ps w | grep '/usr/sbin/dropbear' | grep -v grep | awk '{print $1}' | tr '\\n' ','; echo; ls /tmp | grep -c core")
        c.close(); ok+=1
        lines=[x.strip() for x in o.strip().splitlines()]
        up=lines[0]; mf=lines[1]; dp=lines[2]; cc=lines[3] if len(lines)>3 else "?"
        pids.update([p for p in dp.split(",") if p])
        if i % 4 == 1 or i == 1:
            log("n=%d up=%s %s dropbear=%s cores=%s" % (i, up, mf, dp, cc))
    except Exception as e:
        fails+=1; log("n=%d FAIL %r" % (i, e))
    time.sleep(20)
log("MONITOR DONE ok=%d fails=%d distinct_dropbear_pids=%s" % (ok, fails, sorted(pids)))
