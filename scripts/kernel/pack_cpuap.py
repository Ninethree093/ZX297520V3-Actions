#!/usr/bin/env python3
"""pack_cpuap.py - build the UZ901 (ZX297520V3) kernel package.

Format (reverse engineered from the stock imagefs, see docs/p2-kernel-build.md):

    [384 bytes  cpuap header ]      <- stock header reused verbatim
    [ 64 bytes  uImage header]      <- crc32/hcrc recomputed
    [ N bytes   raw ARM Image ]     <- arch/arm/boot/Image

The whole blob is then cut into 262144-byte slices and each slice is
compressed on its own as an LZMA_ALONE stream (dict 512 KiB, lc3 lp0 pb2),
giving cpuap_00.lzma .. cpuap_NN.lzma - the files U-Boot's chunked loader
("fsload imagefs 0x... /cpuap_%02d.lzma") consumes.
"""
import argparse
import lzma
import os
import struct
import sys
import zlib

CHUNK = 262144
DICT = 524288
BUDGET_STOCK = 2991239          # stock cpuap_*.lzma total, bytes
MARGIN = 65536                  # free space left in the imagefs partition
IH_MAGIC = 0x27051956
LOAD_ADDR = 0x20448000
ENTRY_ADDR = 0x20448000
OS_LINUX, ARCH_ARM, TYPE_KERNEL, COMP_NONE = 5, 2, 2, 0


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def make_uimage(img, name, load=LOAD_ADDR, ep=ENTRY_ADDR, timestamp=0):
    hdr = bytearray(64)
    struct.pack_into(">IIIIIII", hdr, 0, IH_MAGIC, 0, timestamp, len(img), load, ep, crc32(img))
    hdr[28:32] = bytes([OS_LINUX, ARCH_ARM, TYPE_KERNEL, COMP_NONE])
    nm = name.encode("ascii")[:31]
    hdr[32:32 + len(nm)] = nm
    struct.pack_into(">I", hdr, 4, crc32(bytes(hdr)))
    return bytes(hdr)


def lzma_chunk(data):
    filters = [{
        "id": lzma.FILTER_LZMA1,
        "dict_size": DICT,
        "lc": 3, "lp": 0, "pb": 2,
        "mode": lzma.MODE_NORMAL,
        "nice_len": 128,
        "mf": lzma.MF_BT4,
        "depth": 0,
    }]
    out = bytearray(lzma.compress(data, format=lzma.FORMAT_ALONE, filters=filters))
    # liblzma writes "unknown size" (all 0xff) in the 8-byte size field;
    # U-Boot's loader reads it as the chunk's uncompressed size.
    out[5:13] = struct.pack("<Q", len(data))
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True, help="arch/arm/boot/Image")
    ap.add_argument("--hdr", required=True, help="384-byte cpuap header")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--name", default="Linux-3.4.110-rt140")
    ap.add_argument("--budget", type=int, default=BUDGET_STOCK + MARGIN)
    args = ap.parse_args()

    img = open(args.image, "rb").read()
    hdr384 = open(args.hdr, "rb").read()
    if len(hdr384) != 384:
        sys.exit("cpuap header must be 384 bytes, got %d" % len(hdr384))

    uimage = make_uimage(img, args.name)
    stream = hdr384 + uimage + img
    os.makedirs(args.out, exist_ok=True)

    with open(os.path.join(args.out, "uImage"), "wb") as f:
        f.write(uimage)
    with open(os.path.join(args.out, "cpuap_all.bin"), "wb") as f:
        f.write(stream)

    total = 0
    rows = []
    for i in range(0, len(stream), CHUNK):
        chunk = stream[i:i + CHUNK]
        comp = lzma_chunk(chunk)
        name = "cpuap_%02d.lzma" % (i // CHUNK)
        with open(os.path.join(args.out, name), "wb") as f:
            f.write(comp)
        total += len(comp)
        rows.append((name, len(chunk), len(comp)))

    lines = []
    lines.append("kernel package report")
    lines.append("  uImage name    : %s" % args.name)
    lines.append("  Image size     : %d bytes" % len(img))
    lines.append("  stream size    : %d bytes (384 hdr + 64 uImage hdr + Image)" % len(stream))
    lines.append("  chunks         : %d" % len(rows))
    lines.append("  lzma total     : %d bytes" % total)
    lines.append("  stock total    : %d bytes" % BUDGET_STOCK)
    lines.append("  budget         : %d bytes (%d stock + %d free)" % (args.budget, BUDGET_STOCK, MARGIN))
    lines.append("  delta vs stock : %+d bytes" % (total - BUDGET_STOCK))
    lines.append("  fits budget    : %s" % ("yes" if total <= args.budget else "NO"))
    lines.append("")
    lines.append("  chunk                     raw      lzma")
    for name, raw, comp in rows:
        lines.append("  %-22s %8d  %8d" % (name, raw, comp))
    report = "\n".join(lines) + "\n"
    with open(os.path.join(args.out, "package.txt"), "w") as f:
        f.write(report)
    print(report, end="")

    if total > args.budget:
        print("ERROR: compressed kernel does not fit into the imagefs budget", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
