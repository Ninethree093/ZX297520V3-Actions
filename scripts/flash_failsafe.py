import sys, time, json, hashlib, urllib.request, urllib.error, os, uuid

BASE = "http://192.168.72.1"
IMG = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "work", "rootfs_flash.bin")


def get(path, timeout=30):
    req = urllib.request.Request(BASE + path, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def wait_device(max_wait=240):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        try:
            urllib.request.urlopen(BASE + "/", timeout=3).read()
            print("failsafe web reachable after %.1fs" % (time.time() - t0))
            return True
        except Exception as e:
            time.sleep(2)
    return False


def upload(path):
    data = open(path, "rb").read()
    boundary = "----wbfw" + uuid.uuid4().hex
    parts = []
    parts.append(("--%s\r\n" % boundary).encode())
    parts.append(b'Content-Disposition: form-data; name="rootfs"; filename="rootfs.bin"\r\n')
    parts.append(b"Content-Type: application/octet-stream\r\n\r\n")
    parts.append(data)
    parts.append(("\r\n--%s--\r\n" % boundary).encode())
    body = b"".join(parts)
    req = urllib.request.Request(BASE + "/upload", data=body, method="POST")
    req.add_header("Content-Type", "multipart/form-data; boundary=%s" % boundary)
    req.add_header("Content-Length", str(len(body)))
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read().decode("utf-8", "replace").strip()


def run_phase(mode, total, max_iter=400):
    written = 0
    last = None
    for i in range(max_iter):
        txt = get("/flash_step?mode=%s&offset=%d" % (mode, written), timeout=120)
        try:
            j = json.loads(txt)
        except Exception:
            print("bad json:", txt[:200]); return False
        if j.get("status") != "ok":
            print("error:", txt); return False
        w = int(j.get("written", 0))
        if mode == "erase":
            print("erase: %d / %d  (erase_ms=%s)" % (w, total, j.get("erase_ms")), flush=True)
        else:
            print("write: %d / %d  (write_ms=%s)" % (w, total, j.get("write_ms")), flush=True)
        last = j
        written = w
        if j.get("done") == 1:
            return True
    print("too many iterations"); return False


if __name__ == "__main__":
    if not os.path.exists(IMG):
        print("missing image", IMG); sys.exit(1)
    size = os.path.getsize(IMG)
    md5 = hashlib.md5(open(IMG, "rb").read()).hexdigest()
    print("image=%s size=%d md5=%s" % (IMG, size, md5))
    if not wait_device():
        print("failsafe web not reachable"); sys.exit(2)
    r = upload(IMG)
    print("upload ->", r)
    if not r.startswith(str(size)):
        print("WARN upload response unexpected:", r)
    if not run_phase("erase", size):
        print("ERASE FAILED"); sys.exit(3)
    if not run_phase("write", size):
        print("WRITE FAILED"); sys.exit(4)
    try:
        print("reboot ->", get("/reboot", timeout=10)[:200])
    except Exception as e:
        print("reboot (expected disconnect):", e)
    print("DONE_FLASH")
