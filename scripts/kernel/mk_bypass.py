#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mk_bypass.py - build the stage-1 "skip secure_verify" cpuap chunk for stock U-Boot.

How it works (all addresses are stock U-Boot link addresses; stock U-Boot
relocates itself to 0x21df0000 == link base, i.e. reloc_off == 0):

  * stock U-Boot fs_load_arm_image_linux() @ 0x21dff87c (Thumb-2) reads
    chunk0 -> TEMP_LZMA 0x21600000, takes the uImage header at TEMP+0x180,
    computes dest = ih_load - 0x1c0 and memcpy()s the chunk there *before*
    checking `if (guiEfuseStatus == 0) secure_verify(ih_load - 0x1c0)`.
  * guiEfuseStatus lives at 0x21e22cb0 (right after the .data globals of
    gmac/gpio table start 0x21e22cdc).
  * We craft chunk0 with ih_load = 0x21e22e70 -> dest = 0x21e22cb0, so the
    chunk data itself lands on guiEfuseStatus:
        offset 0x000  : 0x00000001  -> guiEfuseStatus = 1  (skip verify)
        offset 0x004  : original .data bytes 0x21e22cb4..0x21e22e30 (kept)
        offset 0x180  : fake uImage header (magic/size/load/ep/dcrc)
        offset 0x1c0  : ARM stub
    The loader then checks guiEfuseStatus (non-zero) -> "Skip Secure Verify",
    computes crc32 over [ih_ep, ih_ep+ih_size) == stub, sets
    bootcmd = " bootm 0x21e22e30" and returns.
  * main_loop runs bootcmd -> bootm parses our fake header, jumps to the stub.
  * stub calls stock fs_load_arm_image_linux("kern") (verify skipped because
    guiEfuseStatus is now 1) which loads /kern_00.lzma.. from imagefs, puts
    the real kernel at 0x20447e40 (ih_load 0x20448000), sets bootcmd to
    " bootm 0x20447fc0" and bi_boot_params to 0x20440100; then the stub sets
    bootargs to the full RAM-boot string (the dbg30 kernel has
    CONFIG_CMDLINE="" so it needs root=/dev/mtdblock4 rootfstype=squashfs,
    which stock add_partition_to_bootargs() does not emit) and finally runs
    "bootm 0x20447fc0" via run_command -> real kernel boots.

IMPORTANT (LZMA container, 2026-12-29): every chunk MUST be an LZMA_ALONE
stream *without* the end-of-stream marker, with the real uncompressed size
in the 8-byte size field - exactly what the stock imagefs chunks are
(encoder SDK LzmaEnc_MemEncode(writeEndMark=0)).  Stock U-Boot's
lzma_decompress() (drivers/misc/lzma.c) calls LzmaDecode(..., LZMA_FINISH_ANY)
and rejects `status == LZMA_STATUS_NOT_FINISHED`: when a liblzma stream with
EOS is decoded to exactly destlen bytes, the decoder stops at dicLimit with
code != 0 -> NOT_FINISHED -> lzma_decompress() returns -1 -> loader returns
-1 -> bootcmd is never set (white LED, no USB).  Python's lzma module always
writes the EOS marker, so we compress with the SDK's lzma.exe (no -eos).
"""
import hashlib
import lzma
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
STOCK = os.path.join(HERE, "stock_uboot_raw.bin")
KDIR = os.environ.get("BYPASS_KDIR") or os.path.join(HERE, "kernel_dbg30", "x")
OUT = os.environ.get("BYPASS_OUT") or os.path.join(HERE, "bypass")

# stock U-Boot addresses (from stock_uboot_raw.bin, base 0x21df0000)
UBOOT_BASE = 0x21DF0000
GUI_EFUSE_STATUS = 0x21E22CB0
FS_LOAD_ARM = 0x21DFF87C          # Thumb entry -> |1 when called
RUN_COMMAND = 0x21DF98C8          # Thumb entry -> |1 when called
SETENV = 0x21DF477C               # Thumb entry -> |1 when called
KERNEL_LOAD = 0x20448000          # real kernel Image load/entry
KERNEL_BOOTM = KERNEL_LOAD - 0x40  # uImage header address (ih_load-0x40)

# The stock kernel has CONFIG_CMDLINE="root=/dev/mtdblock4 rootfstype=squashfs"
# built in (verified in the stock Image at stream offset 0x510520), so stock
# U-Boot's add_partition_to_bootargs() only emits console/mtdparts/boot_reason.
# Our dbg30 kernel has CONFIG_CMDLINE="" -> without root= in bootargs it panics
# with "VFS: Cannot open root device" (white LED, no USB gadget).  This is the
# exact bootargs string that already worked for the dbg30 RAM boot.
ROOT_BOOTARGS = (
    "root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600 "
    "no_console_suspend mtdparts=spi-nor-dt:32k@0x0(zloader),"
    "224k@0x8000(nvrofs),160k@0x40000(uboot),4224k@0x68000(imagefs),"
    "3168k@0x488000(rootfs),384k@0x7a0000(userdata) "
    "boot_reason=0 system=normal"
)

# stage-1 layout
D = GUI_EFUSE_STATUS               # dest of chunk0 == ih_load - 0x1c0
IH_LOAD = D + 0x1C0
HDR_OFF = 0x180
STUB_OFF = 0x1C0
PRESERVE_END = 0x180               # [0x04,0x180) copied from stock image

CHUNK = 262144
DICT = 524288


def crc32(b):
    return zlib.crc32(b) & 0xFFFFFFFF


def make_uimage_header(img_len, load, ep, dcrc, name, os_=5, arch=2, type_=2, comp=0):
    hdr = bytearray(64)
    struct.pack_into(">IIIIIII", hdr, 0, 0x27051956, 0, 0, img_len, load, ep, dcrc)
    hdr[28:32] = bytes([os_, arch, type_, comp])
    nm = name.encode("ascii")[:31]
    hdr[32:32 + len(nm)] = nm
    struct.pack_into(">I", hdr, 4, crc32(bytes(hdr)))
    return bytes(hdr)


def build_stub(base):
    """ARM-mode stub at `base`:
       1) fs_load_arm_image_linux("kern")  -> real kernel at 0x20447e40 / Image 0x20448000
       2) setenv("bootargs", ROOT_BOOTARGS) -> give dbg30 kernel root= (its CONFIG_CMDLINE is empty)
       3) run_command("bootm 0x20447fc0", 0) -> boot the kernel
    """
    ops = [
        ("ldr", 0, "name"),      # r0 = "kern"
        ("ldr", 3, "fs"),        # r3 = fs_load_arm_image_linux | 1
        ("blx", 3),
        ("ldr", 0, "bootargs"),  # r0 = "bootargs"
        ("ldr", 1, "rootargs"),  # r1 = full bootargs string
        ("ldr", 3, "setenv"),    # r3 = setenv | 1
        ("blx", 3),
        ("ldr", 0, "cmd"),       # r0 = "bootm 0x20447fc0"
        ("mov0", 1),             # r1 = 0
        ("ldr", 3, "run"),       # r3 = run_command | 1
        ("blx", 3),
        ("bself",),
    ]
    lit_order = ["name", "fs", "bootargs", "rootargs", "setenv", "cmd", "run"]
    lit_vals = {
        "fs": FS_LOAD_ARM | 1,
        "setenv": SETENV | 1,
        "run": RUN_COMMAND | 1,
    }
    strings = [
        ("name", b"kern\x00"),
        ("bootargs", b"bootargs\x00"),
        ("cmd", ("bootm 0x%x\x00" % KERNEL_BOOTM).encode("ascii")),
        ("rootargs", ROOT_BOOTARGS.encode("ascii") + b"\x00"),
    ]
    code_len = len(ops) * 4
    lit_off = {n: code_len + 4 * i for i, n in enumerate(lit_order)}
    str_off = code_len + 4 * len(lit_order)
    str_off = (str_off + 3) & ~3
    # lay out strings (4-byte aligned)
    cur = str_off
    str_off_map = {}
    for nm, s in strings:
        str_off_map[nm] = cur
        cur += (len(s) + 3) & ~3
    total = cur
    for nm, _ in strings:
        lit_vals.setdefault(nm, base + str_off_map[nm])

    buf = bytearray(total)
    for i, op in enumerate(ops):
        pc = i * 4
        if op[0] in ("ldr", "ldrne"):
            _, rd, lit = op
            target = lit_off[lit]
            off = target - (pc + 8)
            assert 0 <= off < 4096 and off % 4 == 0
            word = 0xE59F0000 | (rd << 12) | off   # cond=E (patched for ldrne)
            if op[0] == "ldrne":
                word = (word & 0x0FFFFFFF) | (1 << 28)
            struct.pack_into("<I", buf, pc, word)
        elif op[0] == "blx":
            struct.pack_into("<I", buf, pc, 0xE12FFF30 | op[1])
        elif op[0] == "mov0":
            struct.pack_into("<I", buf, pc, 0xE3A00000 | (op[1] << 12))
        elif op[0] == "bself":
            struct.pack_into("<I", buf, pc, 0xEAFFFFFE)
        else:
            raise ValueError(op)
    for nm in lit_order:
        struct.pack_into("<I", buf, lit_off[nm], lit_vals[nm])
    for nm, s in strings:
        buf[str_off_map[nm]:str_off_map[nm] + len(s)] = s
    return bytes(buf)


def find_lzma_exe():
    cands = [
        os.environ.get("LZMA_SDK_EXE", ""),
        os.path.join(HERE, "_sdk", "bin", "x64", "lzma.exe"),
        os.path.join(HERE, "_sdk", "bin", "lzma.exe"),
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    raise SystemExit(
        "LZMA SDK lzma.exe not found (need it for no-EOS LZMA_ALONE streams; "
        "set LZMA_SDK_EXE or put it in _sdk/bin/x64/lzma.exe)"
    )


LZMA_RAW_FILTER = [{
    "id": lzma.FILTER_LZMA1, "dict_size": DICT, "lc": 3, "lp": 0, "pb": 2,
}]


def lzma_chunk(data):
    """Compress `data` like the stock imagefs chunks: LZMA_ALONE, prop 0x5d
    (lc3 lp0 pb2), dict 512 KiB, real uncompressed size, NO end marker."""
    exe = find_lzma_exe()
    tmp = tempfile.mkdtemp(prefix="mkbyp_")
    try:
        fi = os.path.join(tmp, "in.bin")
        fo = os.path.join(tmp, "out.lzma")
        with open(fi, "wb") as f:
            f.write(data)
        cmd = [exe, "e", fi, fo, "-d19", "-fb128", "-mfbt4", "-a1",
               "-lc3", "-lp0", "-pb2"]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0 or not os.path.isfile(fo):
            raise RuntimeError("lzma.exe failed (%r): %s"
                               % (r.returncode, r.stdout.decode("ascii", "replace")))
        with open(fo, "rb") as f:
            out = f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    prop = out[0]
    dic = struct.unpack_from("<I", out, 1)[0]
    usz = struct.unpack_from("<Q", out, 5)[0]
    assert prop == 0x5D and dic == DICT and usz == len(data), \
        "bad lzma header: prop=%#x dict=%d usize=%d (want len %d)" % (prop, dic, usz, len(data))
    # decode with liblzma raw: must reproduce data and must NOT hit an EOS marker
    d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=LZMA_RAW_FILTER)
    raw = d.decompress(out[13:], max_length=len(data) + 64)
    assert raw[:len(data)] == data, "lzma roundtrip mismatch (%d vs %d)" % (len(raw), len(data))
    assert not d.eof, "stream carries an EOS marker -> stock lzma_decompress() would reject it"
    return out


def check_stub(stub, base):
    """Static checks of the stub: decode with capstone if present + literal checks."""
    import re
    # literal pool must hold the expected pointers
    words = set(struct.unpack_from("<%dI" % (len(stub) // 4), stub, 0))
    assert FS_LOAD_ARM | 1 in words
    assert SETENV | 1 in words
    assert RUN_COMMAND | 1 in words
    assert (ROOT_BOOTARGS.encode("ascii") + b"\x00") in stub
    assert b"kern\x00" in stub and b"bootargs\x00" in stub
    assert ("bootm 0x%x\x00" % KERNEL_BOOTM).encode("ascii") in stub
    try:
        import capstone
    except Exception:
        print("  (capstone not available, skipping disassembly check)")
        return
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_ARM)
    insns = list(md.disasm(stub[:0x34], base))
    lines = ["    %08x: %-6s %s" % (i.address, i.mnemonic, i.op_str) for i in insns]
    print("\n".join(lines))
    # follow the literal loads: ldr r0/r1/r3, [pc, #imm]
    lits = {}
    for i in insns:
        if i.mnemonic == "ldr" and "[pc" in i.op_str:
            rd, imm = i.op_str.split(",")[0].strip(), int(i.op_str.split("#")[1].rstrip("]"), 0)
            val = struct.unpack_from("<I", stub, i.address - base + 8 + imm)[0]
            lits.setdefault(rd, []).append(val)
            print("      %s -> 0x%08x %r" % (rd, val, stub[val - base:val - base + 24].split(b"\x00")[0]
                                             if base <= val < base + len(stub) else b""))
    return lits


def main():
    stock = open(STOCK, "rb").read()
    os.makedirs(OUT, exist_ok=True)
    stub = build_stub(IH_LOAD)
    check_stub(stub, IH_LOAD)
    hdr = make_uimage_header(len(stub), IH_LOAD, IH_LOAD, crc32(stub),
                             "Linux-3.4.110-rt140")
    stream = bytearray(STUB_OFF + len(stub))
    # offset 0: guiEfuseStatus = 1
    struct.pack_into("<I", stream, 0, 1)
    # offset 4..0x180: preserve original .data bytes at [T+4, T+0x180)
    fo = GUI_EFUSE_STATUS - UBOOT_BASE
    stream[4:PRESERVE_END] = stock[fo + 4: fo + PRESERVE_END]
    stream[HDR_OFF:HDR_OFF + 64] = hdr
    stream[STUB_OFF:STUB_OFF + len(stub)] = stub
    stream = bytes(stream)
    print("stub len %d, stream len %d (0x%x), dest 0x%08x, ih_load 0x%08x"
          % (len(stub), len(stream), len(stream), D, IH_LOAD))
    print("ih_ep 0x%08x, bootm addr 0x%08x, dcrc 0x%08x"
          % (IH_LOAD, IH_LOAD - 0x40, crc32(stub)))

    # --- self checks: emulate stock loader arithmetic ---
    assert struct.unpack_from("<I", stream, 0)[0] == 1
    assert stream[HDR_OFF:HDR_OFF + 4] == b"\x27\x05\x19\x56"
    sz, hl, ep, dc = struct.unpack_from(">IIII", stream, HDR_OFF + 0x0c)
    assert hl == IH_LOAD and ep == IH_LOAD and sz == len(stub) and dc == crc32(stub)
    assert hl - 0x1c0 == D, "dest mismatch"
    # crc32 over [ih_ep, ih_ep+ih_size) in the written image
    img_at = stream[ep - D: ep - D + sz]
    assert img_at == stub and crc32(img_at) == dc
    assert crc32(stub) != 0
    # header crc
    hh = bytearray(hdr); struct.pack_into(">I", hh, 4, 0)
    assert struct.unpack_from(">I", hdr, 4)[0] == crc32(bytes(hh))

    open(os.path.join(OUT, "cpuap_00.lzma"), "wb").write(lzma_chunk(stream))
    open(os.path.join(OUT, "stage1.bin"), "wb").write(stream)
    print("cpuap_00.lzma", os.path.getsize(os.path.join(OUT, "cpuap_00.lzma")), "bytes")

    # --- stage 2: real kernel chunks as kern_00..NN.lzma (no-EOS lzma) ---
    u = open(os.path.join(KDIR, "uImage"), "rb").read()
    img = open(os.path.join(KDIR, "Image"), "rb").read()
    h384 = open(os.path.join(HERE, "..", "..", "github", "scripts", "kernel", "cpuap_hdr_384.bin"), "rb").read()
    allx = h384 + u + img
    allp = os.path.join(KDIR, "cpuap_all.bin")
    if os.path.isfile(allp):
        assert allx == open(allp, "rb").read(), "kernel stream mismatch vs cpuap_all.bin"
    names = []
    total = 0
    for i in range(0, len(allx), CHUNK):
        comp = lzma_chunk(allx[i:i + CHUNK])
        nm = "kern_%02d.lzma" % (i // CHUNK)
        open(os.path.join(OUT, nm), "wb").write(comp)
        names.append(nm)
        total += len(comp)
    print("kern chunks:", len(names), "total", total, "bytes")
    # verify reassembly equals expected kernel stream
    allr = b"".join(lzma.decompress(open(os.path.join(OUT, n), "rb").read()) for n in names)
    assert allr == allx, "kernel stream mismatch"
    print("kernel stream ok:", len(allx), "sha256", hashlib.sha256(allx).hexdigest()[:16])


if __name__ == "__main__":
    main()
