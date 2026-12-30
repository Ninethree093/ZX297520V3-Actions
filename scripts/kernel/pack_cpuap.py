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

IMPORTANT: the stream must NOT contain the LZMA end-of-stream marker and must
store the real uncompressed size in the 8-byte size field (same as the stock
chunks, produced by the LZMA SDK's LzmaEnc_MemEncode(writeEndMark=0)).
U-Boot's lzma_decompress() (drivers/misc/lzma.c) calls LzmaDecode with
LZMA_FINISH_ANY and rejects status == LZMA_STATUS_NOT_FINISHED: when a
liblzma stream (python `lzma`, which always writes the EOS marker) is decoded
to exactly destlen bytes, the decoder stops at dicLimit with code != 0 ->
NOT_FINISHED -> lzma_decompress() returns -1 -> loader returns -1 -> bootcmd
is never set (white LED, no USB).  Therefore we compress with the SDK's
lzma.exe (without -eos) via --lzma-exe / $LZMA_SDK_EXE / PATH.
"""
import argparse
import lzma
import os
import shutil
import struct
import subprocess
import sys
import tempfile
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


def find_lzma_exe(explicit=None):
    cands = [explicit or "", os.environ.get("LZMA_SDK_EXE", ""),
             shutil.which("lzma.exe") or "", shutil.which("lzma") or ""]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    sys.exit("ERROR: LZMA SDK lzma.exe not found (needed for no-EOS LZMA_ALONE chunks).\n"
             "  Get the LZMA SDK from https://www.7-zip.org/sdk.html and pass\n"
             "  --lzma-exe <path to bin/x64/lzma.exe> or set LZMA_SDK_EXE.")


def lzma_chunk(data, lzma_exe):
    """LZMA_ALONE with prop 0x5d (lc3 lp0 pb2), dict 512 KiB, real size, no EOS."""
    tmp = tempfile.mkdtemp(prefix="packcpuap_")
    try:
        fi = os.path.join(tmp, "in.bin")
        fo = os.path.join(tmp, "out.lzma")
        with open(fi, "wb") as f:
            f.write(data)
        # 7z's lzma.exe takes encoder switches; the SDK LzmaUtil build (patched
        # with hardcoded props in build-kernel.sh) accepts only "e in out".
        cmds = [
            [lzma_exe, "e", fi, fo, "-d19", "-fb128", "-mfbt4", "-a1",
             "-lc3", "-lp0", "-pb2"],
            [lzma_exe, "e", fi, fo],
        ]
        r = None
        for cmd in cmds:
            if os.path.exists(fo):
                os.remove(fo)
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if r.returncode == 0 and os.path.isfile(fo):
                break
        if r.returncode != 0 or not os.path.isfile(fo):
            raise RuntimeError("lzma encoder failed (%r): %s"
                               % (r.returncode, r.stdout.decode("ascii", "replace")))
        with open(fo, "rb") as f:
            out = f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    prop, dic, usz = out[0], struct.unpack_from("<I", out, 1)[0], struct.unpack_from("<Q", out, 5)[0]
    if prop != 0x5D or dic != DICT or usz != len(data):
        raise RuntimeError("bad lzma header: prop=%#x dict=%d usize=%d (want len %d)"
                           % (prop, dic, usz, len(data)))
    # sanity: decodes to data and carries no EOS marker
    filt = [{"id": lzma.FILTER_LZMA1, "dict_size": DICT, "lc": 3, "lp": 0, "pb": 2}]
    d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
    raw = d.decompress(out[13:], max_length=len(data) + 64)
    if raw[:len(data)] != data:
        raise RuntimeError("lzma roundtrip mismatch")
    if d.eof:
        raise RuntimeError("lzma stream has an EOS marker; stock loader would reject it")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True, help="arch/arm/boot/Image")
    ap.add_argument("--hdr", required=True, help="384-byte cpuap header")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--name", default="Linux-3.4.110-rt140")
    ap.add_argument("--budget", type=int, default=BUDGET_STOCK + MARGIN)
    ap.add_argument("--lzma-exe", default=None,
                    help="LZMA SDK lzma.exe (default: $LZMA_SDK_EXE or lzma.exe in PATH)")
    args = ap.parse_args()
    lzma_exe = find_lzma_exe(args.lzma_exe)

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
        comp = lzma_chunk(chunk, lzma_exe)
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
