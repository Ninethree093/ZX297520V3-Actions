#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wrap a raw binary into a legacy U-Boot uImage (64 B header + payload).

Usage: python3 mkprobe_uimage.py <in.bin> <out.uImage> [load_ep_hex] [name]
"""
import struct
import sys
import time
import zlib

IH_MAGIC = 0x27051956
IH_OS_LINUX = 5
IH_ARCH_ARM = 2
IH_TYPE_KERNEL = 2
IH_COMP_NONE = 0


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    src, dst = sys.argv[1], sys.argv[2]
    addr = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0x21100000
    name = (sys.argv[4] if len(sys.argv) > 4 else "uz901-usb-probe").encode()[:31]
    payload = open(src, "rb").read()
    hdr = bytearray(struct.pack(
        ">IIIIIII4B",
        IH_MAGIC, 0, int(time.time()), len(payload), addr, addr,
        zlib.crc32(payload) & 0xFFFFFFFF,
        IH_OS_LINUX, IH_ARCH_ARM, IH_TYPE_KERNEL, IH_COMP_NONE))
    hdr += name.ljust(32, b"\0")
    assert len(hdr) == 64
    hcrc = zlib.crc32(bytes(hdr)) & 0xFFFFFFFF
    struct.pack_into(">I", hdr, 4, hcrc)
    with open(dst, "wb") as f:
        f.write(bytes(hdr))
        f.write(payload)
    print("uImage: %s (%d B payload, load/ep=0x%08X, hcrc=0x%08X, dcrc=0x%08X)"
          % (dst, len(payload), addr, hcrc, zlib.crc32(payload) & 0xFFFFFFFF))


if __name__ == "__main__":
    main()
