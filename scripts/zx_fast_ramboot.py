#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fast BootROM sync watcher + ramboot.

The BootROM fallback USB download mode only waits a short moment for the
host's 0x5A sync byte right after enumeration (try_sync_with_host timeout).
This script polls the DL1 serial port every ~20ms and spams 0x5A until the
0xA5 ACK arrives, then immediately runs the full ramboot sequence
(Joselito exploit -> stage1 openloader -> stage2 uboot_failsafe) on the same
open port, without releasing it.

Usage: python -u -B fast_ramboot.py [timeout_seconds]
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
import zx_rescue as zx  # noqa: E402

import serial  # noqa: E402

WAIT = int(sys.argv[1]) if len(sys.argv) > 1 else 300


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def find_dl1():
    try:
        for port, score, desc in zx._serial_candidates():
            if score <= 3:
                return port, desc
    except Exception as e:
        log("scan error: %r" % (e,))
    return None, ""


def sync_loop(deadline):
    ser = None
    port = None
    opened_at = 0.0
    last_scan = 0.0
    last_probe_print = 0.0
    while time.time() < deadline:
        now = time.time()
        if ser is None:
            if now - last_scan < 0.05:
                time.sleep(0.02)
                continue
            last_scan = now
            p, desc = find_dl1()
            if not p:
                continue
            try:
                s = serial.Serial(p, 115200, timeout=0.02, write_timeout=0.3)
                try:
                    s.set_buffer_size(rx_size=65536, tx_size=65536)
                except Exception:
                    pass
                ser, port, opened_at = s, p, now
                log("opened %s (%s), spamming 0x5A ..." % (p, desc))
            except Exception:
                ser = None
            continue
        # port is open: try sync
        try:
            ser.reset_input_buffer()
            ser.write(b"\x5a")
            ack = ser.read(1)
            if ack and ack[0] == 0xA5:
                log("SYNC OK on %s after %.1fs" % (port, time.time() - opened_at))
                return ser, port
            if ack:
                log("got unexpected byte %02x" % ack[0])
            if now - opened_at > 3.0:
                # port likely enumerated before BootROM entered its sync window,
                # or device re-enumerating; reopen and keep polling
                try:
                    ser.close()
                except Exception:
                    pass
                ser = None
        except Exception as e:
            log("serial error %r, reopening" % (e,))
            try:
                ser.close()
            except Exception:
                pass
            ser = None
            time.sleep(0.05)
            continue
        if now - last_probe_print > 5.0:
            last_probe_print = now
            log("still spamming 0x5A on %s ..." % port)
        time.sleep(0.02)
    return None, None


def main():
    log("waiting for BootROM sync window (timeout %ds) ..." % WAIT)
    deadline = time.time() + WAIT
    ser, port = sync_loop(deadline)
    if ser is None:
        log("TIMEOUT: no 0xA5 handshake within %ds" % WAIT)
        return 2

    stage1 = zx.load_stage1(None)
    stage2 = zx.load_stage2(None)
    stage1, entry = zx.prepare_stage1(stage1, zx.STAGE1_BASE)
    tp = zx.SerialTransport(ser, port)
    try:
        zx.do_joselito(tp, entry)
        zx.do_download(tp, stage1, zx.STAGE1_BASE,
                       chunk_size=zx.STAGE1_CHUNK, label="stage1")
        zx.do_jump(tp, zx.STAGE1_BASE)
        time.sleep(0.5)
        log("---- stage2: Openloader handshake ----")
        if not zx.wait_for_handshake(tp, max_wait=30.0, banner="Openloader 握手"):
            log("Openloader handshake failed")
            return 3
        zx.do_download(tp, stage2, zx.STAGE2_BASE_MAINLINE,
                       chunk_size=zx.STAGE2_CHUNK, label="stage2")
        zx.do_jump(tp, zx.STAGE2_BASE_MAINLINE)
    except Exception as e:
        log("ramboot failed: %r" % (e,))
        return 4
    finally:
        try:
            ser.close()
        except Exception:
            pass

    log("uboot_failsafe loaded, waiting for web 192.168.72.1 ...")
    w = zx.FailsafeWeb(zx.DEFAULT_WEB)
    if w.wait(timeout=90):
        log("WEB FAILSAFE ONLINE")
        return 0
    log("web wait timed out")
    return 5


if __name__ == "__main__":
    sys.exit(main())
