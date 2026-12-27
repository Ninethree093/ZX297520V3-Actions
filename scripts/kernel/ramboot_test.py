#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ramboot_test.py - RAM-boot the self-built vendor 3.4 kernel on UZ901 (no flash writes).

Flow (nothing is written to SPI NOR flash at any point):

  1. (optional but recommended) full 8MB flash backup through the proven
     uboot_failsafe Web flow -> backup file, so recovery is guaranteed.
  2. RAM-boot a UZ901-safe mainline U-Boot (built by build-uboot.sh) as
     openloader's stage2 through the USB BootROM download protocol
     (reuses zx_rescue.py: BootROM -> openloader stage1 -> U-Boot at 0x21DF0000).
  3. U-Boot exposes a CDC-ACM console on USB (VID 1337:0042, Windows usbser.sys,
     no driver needed).  Over that console we send `loady 0x21000000` and
     transfer the legacy uImage (64B header + raw ARM Image) with YMODEM.
  4. `bootm 0x21000000` jumps into the self-built kernel with ATAGs
     (machid 7523, stock bootargs).  If it panics/hangs, power-cycle the device:
     flash is untouched, the stock system still boots.

Usage:
  python scripts/kernel/ramboot_test.py --uboot u-boot.bin --kernel uImage_boot.bin
  python scripts/kernel/ramboot_test.py --uboot u-boot.bin --kernel uImage_boot.bin --skip-backup
"""
import argparse
import hashlib
import os
import re
import struct
import threading
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS_DIR)
import zx_rescue as zr  # noqa: E402

SOH, STX, EOT, ACK, NAK, CAN = 0x01, 0x02, 0x04, 0x06, 0x15, 0x18
CRC_EOF = 0x1A
UBOOT_VID, UBOOT_PID = 0x1337, 0x0042
# debug kernel: g_serial CDC-ACM gadget (drivers/usb/gadget/serial.c defaults)
DEBUG_VID, DEBUG_PID = 0x0525, 0xa4a8
IH_MAGIC = 0x27051956


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def info(msg):
    print(msg, flush=True)


def crc16_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# file validation
# ---------------------------------------------------------------------------
def validate_uboot(path):
    if not os.path.isfile(path):
        raise SystemExit("找不到 U-Boot 文件: %s" % path)
    data = open(path, "rb").read()
    if len(data) < 4096 or len(data) > 0x1F0000:
        raise SystemExit("U-Boot 大小异常: %d bytes (期望 4KB~2MB)" % len(data))
    # ARM reset vector: first instruction is a branch (0xEA......) or ldr pc
    w0 = struct.unpack_from("<I", data, 0)[0]
    if (w0 >> 24) not in (0xEA, 0xE5, 0xE1):
        print("[!] 警告: u-boot.bin 首字 0x%08X 不像 ARM 向量表，确认不是别的文件" % w0)
    return data


def validate_uimage(path):
    if not os.path.isfile(path):
        raise SystemExit("找不到内核 uImage 文件: %s" % path)
    data = open(path, "rb").read()
    if len(data) < 64:
        raise SystemExit("uImage 太小")
    magic, hcrc, ts, size, load, ep, dcrc = struct.unpack_from(">IIIIIII", data, 0)
    if magic != IH_MAGIC:
        raise SystemExit("uImage magic 错误: 0x%08X（需要 64B 头 + Image 的 legacy uImage）" % magic)
    img = data[64:]
    if len(img) != size:
        raise SystemExit("uImage 长度不符: header size=%d, payload=%d" % (size, len(img)))
    hdr = bytearray(data[:64])
    hdr[4:8] = b"\0\0\0\0"
    if zlib.crc32(bytes(hdr)) & 0xFFFFFFFF != hcrc:
        raise SystemExit("uImage 头 CRC 错误")
    if zlib.crc32(img) & 0xFFFFFFFF != dcrc:
        raise SystemExit("uImage 数据 CRC 错误")
    if load != 0x20448000 or ep != 0x20448000:
        print("[!] 警告: uImage load=0x%08X ep=0x%08X（stock 为 0x20448000）" % (load, ep))
    print("[+] uImage 校验通过: payload=%d bytes, load=0x%08X, name=%r"
          % (size, load, data[32:64].split(b"\0")[0].decode("latin-1")))
    return data


# ---------------------------------------------------------------------------
# USB ACM port discovery (U-Boot gadget 1337:0042)
# ---------------------------------------------------------------------------
def _win_acm_candidates(vid=UBOOT_VID, pid=UBOOT_PID):
    out = []
    try:
        import winreg
    except Exception:
        return out
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB")
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
                i += 1
            except OSError:
                break
            low = name.lower()
            if ("vid_%04x" % vid) not in low or ("pid_%04x" % pid) not in low:
                continue
            try:
                sub = winreg.OpenKey(root, name)
            except OSError:
                continue
            with sub:
                j = 0
                while True:
                    try:
                        inst = winreg.EnumKey(sub, j)
                        j += 1
                    except OSError:
                        break
                    try:
                        dp = winreg.OpenKey(sub, inst + r"\Device Parameters")
                        with dp:
                            port = winreg.QueryValueEx(dp, "PortName")[0]
                        if port:
                            out.append(str(port))
                    except OSError:
                        pass
    return out


def _posix_acm_candidates(vid=UBOOT_VID, pid=UBOOT_PID):
    import glob
    out = []
    for dev in sorted(glob.glob("/dev/ttyACM*")):
        name = os.path.basename(dev)
        try:
            real = os.path.realpath("/sys/class/tty/%s/device" % name)
            parent = os.path.dirname(real)
            vid_s = open(os.path.join(parent, "idVendor")).read().strip().lower()
            pid_s = open(os.path.join(parent, "idProduct")).read().strip().lower()
            if vid_s == "%04x" % vid and pid_s == "%04x" % pid:
                out.append(dev)
        except Exception:
            pass
    return out


def find_acm_port(vid=UBOOT_VID, pid=UBOOT_PID):
    if os.name == "nt":
        return _win_acm_candidates(vid, pid)
    return _posix_acm_candidates(vid, pid)


def wait_acm(timeout=90, vid=UBOOT_VID, pid=UBOOT_PID, label="U-Boot USB 串口"):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        ports = find_acm_port(vid, pid)
        if ports:
            return ports[0]
        if int(time.time() - t0) % 5 == 0 and last != int(time.time() - t0):
            last = int(time.time() - t0)
            info("    等待 %s (%04x:%04x CDC-ACM) 出现... %ds" % (label, vid, pid, last))
        time.sleep(0.5)
    return None


def capture_debug_log(path, timeout=90, seconds=30):
    """Wait for the debug kernel's g_serial CDC-ACM (0525:a4a8) and dump its log."""
    info("")
    info("---- 等待内核 USB 日志串口 (0525:a4a8 g_serial CDC-ACM) ----")
    port = wait_acm(timeout, DEBUG_VID, DEBUG_PID, label="内核日志串口")
    if not port:
        info("[!] 内核 USB 日志串口未出现（内核可能在 g_serial 初始化之前就停了）")
        return False
    info("[+] 内核日志串口: %s，打开并读取 %d 秒..." % (port, seconds))
    ser = None
    t0 = time.time()
    while time.time() - t0 < 15.0:
        try:
            ser = zr._open_serial(port, 115200)
            break
        except Exception:
            time.sleep(0.5)
    if ser is None:
        info("[!] 打开 %s 失败" % port)
        return False
    buf = bytearray()
    end = time.time() + seconds
    try:
        while time.time() < end:
            chunk = ser.read(4096)
            if chunk:
                buf += chunk
    finally:
        try:
            ser.close()
        except Exception:
            pass
    try:
        open(path, "wb").write(bytes(buf))
    except Exception as e:
        info("[!] 写入 %s 失败: %s" % (path, e))
    info("[+] 已收到 %d 字节内核日志 -> %s" % (len(buf), path))
    info("---- 内核日志 ----")
    try:
        sys.stdout.write(buf.decode("utf-8", "replace"))
        sys.stdout.flush()
    except Exception:
        pass
    info("")
    info("---- 日志结束 ----")
    return len(buf) > 0


def usb_present(timeout=15):
    """Return set of 'vid:pid' (lowercase) for USB devices currently present."""
    if os.name != "nt":
        return set()
    ps = ("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^USB\\\\VID_' } "
          "| ForEach-Object { $_.InstanceId }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, timeout=timeout)
        out = set()
        for line in (r.stdout or "").splitlines():
            m = re.search(r"USB\\VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", line)
            if m:
                out.add("%s:%s" % (m.group(1).lower(), m.group(2).lower()))
    except Exception:
        out = set()
    try:
        from serial.tools import list_ports
        for cp in list_ports.comports():
            if cp.vid is not None and cp.pid is not None:
                out.add("%04x:%04x" % (cp.vid, cp.pid))
    except Exception:
        pass
    return out


def watch_after_boot(base_usb, debug_log=None, timeout=90, debug_seconds=30):
    """After the jump, watch the USB topology to see whether the kernel takes over USB."""
    info("")
    info("---- 步骤 4b: 监视 USB 拓扑（最多 %d 秒）----" % timeout)
    prev = set(base_usb)
    t0 = time.time()
    last_status = -100
    deadline = t0 + timeout
    saw_uboot_gone = False
    while time.time() < deadline:
        cur = usb_present()
        if cur != prev:
            gone = prev - cur
            new = cur - prev
            if gone:
                info("[*] %4ds USB 设备消失: %s" % (int(time.time() - t0), ", ".join(sorted(gone))))
                if "1337:0042" in gone:
                    saw_uboot_gone = True
                    info("    -> U-Boot 的 1337:0042 已断开：内核接管/复位了 USB 控制器（内核在运行）")
            if new:
                info("[+] %4ds 新 USB 设备: %s" % (int(time.time() - t0), ", ".join(sorted(new))))
            prev = cur
        if "0525:a4a8" in cur and debug_log:
            info("[+] 内核调试串口 0525:a4a8 出现，读取 %d 秒日志..." % debug_seconds)
            port = None
            for _ in range(20):
                ports = find_acm_port(DEBUG_VID, DEBUG_PID)
                if ports:
                    port = ports[0]
                    break
                time.sleep(0.5)
            if port:
                ser = None
                t1 = time.time()
                while time.time() - t1 < 90.0:
                    res = {}
                    def _try_open(p=port):
                        try:
                            res['s'] = zr._open_serial(p, 115200)
                        except Exception as e:
                            res['e'] = e
                    th = threading.Thread(target=_try_open)
                    th.daemon = True
                    th.start()
                    th.join(10.0)
                    if 's' in res:
                        ser = res['s']
                        break
                    info("[!] 打开调试串口 %s 未成功(%s)，重试..." % (port, res.get('e', 'timeout')))
                    time.sleep(0.5)
                if ser is not None:
                    buf = bytearray()
                    end = time.time() + debug_seconds
                    try:
                        while time.time() < end:
                            try:
                                chunk = ser.read(4096)
                            except Exception:
                                time.sleep(0.2)
                                continue
                            if chunk:
                                buf += chunk
                    finally:
                        try:
                            ser.close()
                        except Exception:
                            pass
                    try:
                        open(debug_log, "wb").write(bytes(buf))
                    except Exception as e:
                        info("[!] 写入 %s 失败: %s" % (debug_log, e))
                    info("[+] 已收到 %d 字节内核日志 -> %s" % (len(buf), debug_log))
                    info("---- 内核日志 ----")
                    try:
                        sys.stdout.write(buf.decode("utf-8", "replace"))
                        sys.stdout.flush()
                    except Exception:
                        pass
                    info("")
                    info("---- 日志结束 ----")
                    return
        now = int(time.time() - t0)
        if now - last_status >= 10:
            last_status = now
            info("    [%3ds] 当前 USB: %s" % (now, ", ".join(sorted(cur)) if cur else "(无)"))
        time.sleep(1.5)
    info("---- 监视结束（%d 秒）----" % timeout)
    info("    最终 USB 设备: %s" % (", ".join(sorted(prev)) if prev else "(无)"))
    if "1337:0042" in prev:
        info("[!] U-Boot 的 1337:0042 始终存在：内核没有复位 USB 控制器（大概率没跑到 USB 驱动初始化）")
    elif saw_uboot_gone:
        info("[*] 1337:0042 已消失，但没有出现 0525:a4a8：内核动了 USB 但 gadget 未枚举")


# ---------------------------------------------------------------------------
# serial I/O helpers
# ---------------------------------------------------------------------------
def read_until(ser, needles, timeout, echo=False):
    """Read until one of needles (bytes) appears. Returns (buf, matched_or_None)."""
    buf = bytearray()
    end = time.time() + timeout
    while time.time() < end:
        chunk = ser.read(4096)
        if not chunk:
            continue
        buf += chunk
        if echo:
            try:
                sys.stdout.write(chunk.decode("utf-8", "replace"))
                sys.stdout.flush()
            except Exception:
                pass
        for n in needles:
            if n in buf:
                return bytes(buf), n
    return bytes(buf), None


def wait_byte(ser, want, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        b = ser.read(1)
        if b:
            if b[0] == want:
                return True
            # ignore echoed/other noise
    return False


# ---------------------------------------------------------------------------
# YMODEM sender (batch, CRC16, 1024-byte blocks) for U-Boot `loady`
# ---------------------------------------------------------------------------
def _ymodem_frame(seq, payload):
    crc = crc16_xmodem(payload)
    hdr = bytes([SOH if len(payload) == 128 else STX, seq & 0xFF, (~seq) & 0xFF])
    return hdr + payload + bytes([(crc >> 8) & 0xFF, crc & 0xFF])


def _send_and_ack(ser, frame, timeout=5.0, retries=10, label=""):
    for _ in range(retries):
        ser.write(frame)
        end = time.time() + timeout
        while time.time() < end:
            b = ser.read(1)
            if not b:
                continue
            c = b[0]
            if c == ACK:
                return True
            if c == NAK:
                break
            if c == CAN:
                return False
        else:
            # timeout -> retry
            continue
    return False


def ymodem_send(ser, data, name="uImage"):
    # wait for receiver 'C'
    info("    YMODEM: 等待接收端 'C' ...")
    got_c = False
    end = time.time() + 15.0
    while time.time() < end:
        b = ser.read(1)
        if b and b[0] == ord("C"):
            got_c = True
            break
    if not got_c:
        raise RuntimeError("没有收到 YMODEM 'C' 请求")

    # block 0: filename + decimal size
    payload = name.encode("ascii") + b"\0" + str(len(data)).encode("ascii") + b"\0"
    payload = payload.ljust(128, b"\0")
    if not _send_and_ack(ser, _ymodem_frame(0, payload), label="block0"):
        raise RuntimeError("YMODEM block0 未收到 ACK")
    if not wait_byte(ser, ord("C"), timeout=10.0):
        raise RuntimeError("YMODEM block0 后未收到 'C'")

    total = len(data)
    seq = 1
    offset = 0
    blocks = (total + 1023) // 1024
    t0 = time.time()
    n = 0
    while offset < total:
        chunk = data[offset:offset + 1024]
        if len(chunk) < 1024:
            chunk = chunk.ljust(1024, bytes([CRC_EOF]))
        if not _send_and_ack(ser, _ymodem_frame(seq, chunk), timeout=3.0, retries=20, label="block%d" % seq):
            raise RuntimeError("YMODEM 第 %d 块失败（offset %d）" % (seq, offset))
        seq = (seq + 1) & 0xFF
        offset += 1024
        n += 1
        if n % 50 == 0 or offset >= total:
            dt = max(0.001, time.time() - t0)
            pct = 100.0 * min(offset, total) / total
            info("    YMODEM: %5.1f%%  %d/%d KB  %.1f KB/s" % (pct, min(offset, total) // 1024, total // 1024, offset / 1024.0 / dt))

    # EOT -> ACK, receiver then sends 'C' for the final (empty) header
    if not _send_and_ack(ser, bytes([EOT]), timeout=3.0, retries=10, label="EOT"):
        raise RuntimeError("YMODEM EOT 未收到 ACK")
    # final empty block 0
    empty = bytes(128)
    try:
        _send_and_ack(ser, _ymodem_frame(0, empty), timeout=3.0, retries=5, label="final")
    except Exception:
        pass
    return blocks


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="RAM-boot self-built kernel on UZ901 (no flash writes)")
    ap.add_argument("--uboot", required=True, help="UZ901-safe mainline u-boot.bin (from build-uboot.sh)")
    ap.add_argument("--kernel", required=True, help="legacy uImage = 64B uImage header + raw Image")
    ap.add_argument("--backup", default="backup_8M.bin", help="full 8MB backup file path (default backup_8M.bin)")
    ap.add_argument("--skip-backup", action="store_true", help="跳过整片备份（不推荐；RAM 引导本身不写 flash）")
    ap.add_argument("--load-addr", type=lambda x: int(x, 0), default=0x21000000,
                    help="loady 加载地址 [默认 0x21000000]")
    ap.add_argument("--port", default=None, help="下载模式串口（传给 zx_rescue，如 COM22）")
    ap.add_argument("--acm-port", default=None, help="U-Boot USB ACM 串口（默认自动识别 1337:0042）")
    ap.add_argument("--wait", type=int, default=1800, help="等待进入下载模式秒数 [默认 1800]")
    ap.add_argument("--acm-timeout", type=int, default=120, help="等待 U-Boot ACM 串口秒数 [默认 120]")
    ap.add_argument("--debug-log", default=None, metavar="FILE",
                    help="bootm 后等待内核 g_serial 串口 (0525:a4a8) 并把内核日志保存到 FILE（调试内核用）")
    ap.add_argument("--debug-log-timeout", type=int, default=90, help="等待内核日志串口秒数 [默认 90]")
    ap.add_argument("--debug-log-seconds", type=int, default=30, help="读取内核日志秒数 [默认 30]")
    ap.add_argument("--yes", action="store_true", help="跳过开始前的确认")
    args = ap.parse_args(argv)

    uboot = validate_uboot(args.uboot)
    kernel = validate_uimage(args.kernel)

    info("=" * 70)
    info("  UZ901 RAM 引导测试（只写 DDR，不写 flash）")
    info("    U-Boot : %s (%d bytes, sha256 %s)" % (args.uboot, len(uboot), sha256_file(args.uboot)[:16]))
    info("    Kernel : %s (%d bytes, sha256 %s)" % (args.kernel, len(kernel), sha256_file(args.kernel)[:16]))
    info("  安全说明:")
    info("    * 全程不调用 /flash_step、不擦除/不写入 SPI NOR；设备断电重启即回到原厂系统。")
    info("    * 最坏情况（内核挂死/黑屏）：拔 USB、断电重上电即可；需要重刷时用 zx_rescue.py。")
    info("=" * 70)
    if not args.yes:
        try:
            ans = input("确认开始？输入大写 YES 继续: ").strip()
        except EOFError:
            ans = ""
        if ans != "YES":
            info("已取消")
            return 1

    # ---- step 1: backup (optional) ---------------------------------------
    if args.skip_backup:
        info("[!] 已跳过整片备份（--skip-backup）")
    elif os.path.isfile(args.backup) and os.path.getsize(args.backup) == 8 * 1024 * 1024:
        info("[+] 已有整片备份: %s (sha256 %s)" % (args.backup, sha256_file(args.backup)[:16]))
    else:
        info("")
        info("---- 步骤 1/4: 整片 flash 备份 -> %s ----" % args.backup)
        info("  设备会先进入 uboot_failsafe（RAM 引导，不改 flash）再通过 HTTP 读出 8MB。")
        info("  请按提示短接 BOOT+1.8V 并插入 USB（如果还没做）。")
        rc = subprocess.call([sys.executable, "-B", os.path.join(SCRIPTS_DIR, "zx_rescue.py"),
                              "backup", "full", "-o", args.backup,
                              "--port", args.port] if args.port else
                             [sys.executable, "-B", os.path.join(SCRIPTS_DIR, "zx_rescue.py"),
                              "backup", "full", "-o", args.backup])
        if rc != 0 or not os.path.isfile(args.backup):
            info("[!] 备份失败，已中止（未做任何 RAM 引导）")
            return 1
        info("[+] 备份完成: %s (%d bytes, sha256 %s)"
             % (args.backup, os.path.getsize(args.backup), sha256_file(args.backup)))
        info("")
        info("---- 现在请把设备断电，然后再次短接 BOOT+1.8V 并插入 USB ----")
        info("     （上一步设备停在 Web Failsafe，需要重新进入下载模式）")

    # ---- step 2: RAM-boot mainline U-Boot as stage2 ----------------------
    info("")
    info("---- 步骤 2/4: BootROM -> openloader -> mainline U-Boot (0x21DF0000) ----")
    ns = argparse.Namespace(
        browser=False,
        web_url=zr.DEFAULT_WEB,
        stage1=None,
        stage2=args.uboot,
        sram=zr.STAGE1_BASE,
        ddr=zr.STAGE2_BASE_MAINLINE,
        exploit=True,
        wait=args.wait,
        port=args.port,
        usb_bulk=False,
        no_wait_web=True,
        web_wait=1,
    )
    try:
        ok = zr.do_ramboot(ns, web=None)
    except KeyboardInterrupt:
        info("用户中断")
        return 130
    if not ok:
        info("[!] stage2 下载失败，设备仍在下载模式或已复位；未写 flash，可重试")
        return 1

    # ---- step 3: U-Boot ACM console + YMODEM load ------------------------
    info("")
    info("---- 步骤 3/4: 连接 U-Boot USB 串口并 loady 内核 ----")
    port = args.acm_port
    if port:
        info("    使用指定 ACM 串口: %s" % port)
    else:
        port = wait_acm(args.acm_timeout)
    if not port:
        info("[!] 未发现 U-Boot USB 串口 (VID 1337:0042)")
        info("    设备管理器里看是否出现 'USB 串行设备'；U-Boot 已从 RAM 运行，断电重启即可恢复原系统。")
        return 1
    info("[+] U-Boot ACM 串口: %s" % port)
    # Windows usbser.sys enumerates the COM port name a moment before the port
    # is actually openable (CreateFileW returns ERROR_ACCESS_DENIED / WinError 5
    # during that window), so retry for a while instead of failing at once.
    ser = None
    last_err = None
    t_open = time.time()
    while time.time() - t_open < 30.0:
        try:
            ser = zr._open_serial(port, 115200)
            break
        except Exception as e:
            last_err = e
            time.sleep(0.5)
    if ser is None:
        info("[!] 打开 %s 失败: %s" % (port, last_err))
        return 1
    try:
        buf, hit = read_until(ser, [b"=> ", b"U-Boot ready"], timeout=25.0, echo=True)
        if not hit:
            info("[!] 未看到 U-Boot 提示符，尝试直接发送命令...")
        ser.write(b"\r")
        time.sleep(0.3)
        ser.read(4096)
        cmd = ("loady 0x%08X\r" % args.load_addr).encode()
        info("[*] 发送: loady 0x%08X" % args.load_addr)
        ser.write(cmd)
        buf, hit = read_until(ser, [b"Ready for binary", b"ymodem", b"## "], timeout=15.0, echo=True)
        if not hit:
            info("[!] 没看到 'Ready for binary (ymodem)'，输出: %r" % buf[-300:])
            return 1
        ymodem_send(ser, kernel, name="uImage")
        info("[+] YMODEM 发送完成，等待 U-Boot 确认...")
        buf, hit = read_until(ser, [b"Total Size", b"=> "], timeout=30.0, echo=True)
        # verify size if printed
        txt = buf.decode("latin-1", "replace")
        if "Total Size" in txt:
            import re
            m = re.search(r"Total Size\s*=\s*0x[0-9a-fA-F]+\s*=\s*(\d+)", txt)
            if m:
                got = int(m.group(1))
                if got != len(kernel):
                    info("[!] 大小不一致: U-Boot 收到 %d，期望 %d" % (got, len(kernel)))
                    return 1
                info("[+] U-Boot 已收到 %d 字节，与本地一致" % got)
        else:
            info("[!] 未看到 Total Size，输出尾部: %r" % buf[-200:])
            return 1

        # ---- step 4: bootm ------------------------------------------------
        info("")
        info("---- 步骤 4/4: bootm 0x%08X ----" % args.load_addr)
        base_usb = usb_present()
        info("    bootm 前 USB 设备: %s" % (", ".join(sorted(base_usb)) if base_usb else "(未枚举)"))
        ser.write(("bootm 0x%08X\r" % args.load_addr).encode())
        buf, hit = read_until(ser, [b"Starting kernel", b"Transferring control", b"## Application terminated",
                                    b"ERROR", b"Bad Magic", b"=> "], timeout=25.0, echo=True)
        txt = buf.decode("latin-1", "replace")
        if "Starting kernel" in txt or "Transferring control" in txt:
            info("")
            info("=" * 70)
            info("[+] bootm 已跳转到内核（0x20448000）。")
            info("    串口控制台是 ttyS1 (1.8V UART)，USB ACM 会在内核接管 USB 后断开，这是正常的。")
            info("    如果内核正常启动，设备会在 10~40 秒内重新出现网络（WiFi 热点 / USB RNDIS 0525:a4aa），")
            info("    可用 SSH/Web 验证；若 60 秒内没有任何反应，说明内核在该配置下启动失败。")
            info("    恢复方法：拔掉 USB、给设备断电再上电 —— flash 未改动，原厂系统会正常启动。")
            info("=" * 70)
            try:
                ser.close()
            except Exception:
                pass
            watch_after_boot(base_usb, args.debug_log,
                             args.debug_log_timeout if args.debug_log else 60,
                             args.debug_log_seconds)
        elif "ERROR" in txt or "Bad Magic" in txt or "Application terminated" in txt:
            info("[!] bootm 失败，输出见上。设备仍由 U-Boot 控制，可重试或断电恢复。")
            return 1
        else:
            info("[!] bootm 后未看到明确的跳转信息，请查看上面的输出。")
            return 1
        return 0
    finally:
        try:
            ser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
