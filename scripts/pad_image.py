#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 squashfs 镜像补零到 UZ901 rootfs 分区大小（3,244,032 字节）。

用法: python3 pad_image.py <rootfs_new.bin> [rootfs_flash.bin] [总大小，默认 3244032]
"""
import hashlib
import os
import sys

PART_SIZE = 3244032

src = sys.argv[1]
dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(src), "rootfs_flash.bin")
total = int(sys.argv[3]) if len(sys.argv) > 3 else PART_SIZE

data = open(src, "rb").read()
if len(data) > total:
    print("ERROR: image %d > partition %d" % (len(data), total))
    sys.exit(1)
out = data + b"\x00" * (total - len(data))
open(dst, "wb").write(out)
print("src=%s (%d) -> dst=%s (%d) md5=%s" % (src, len(data), dst, len(out), hashlib.md5(out).hexdigest()))
