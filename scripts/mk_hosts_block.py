#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 AdAway 默认 hosts 列表转换为 UZ901 去广告用的紧凑 hosts 文件。

用法:
    python3 mk_hosts_block.py [输入 hosts.txt] [输出 hosts.block]

输出格式: 每行 `0.0.0.0 d1 d2 ... d8`（dnsmasq addn-hosts 支持一行多个域名），
只保留 127.0.0.1 / 0.0.0.0 指向的广告与追踪域名，去重、去掉 localhost。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "adaway-hosts.txt")
dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "overlay", "etc", "uz901", "hosts.block")

SKIP = {"localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost", "ip6-loopback"}

doms = []
seen = set()
for line in open(src, encoding="utf-8", errors="ignore"):
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    parts = line.split()
    if len(parts) < 2 or parts[0] not in ("127.0.0.1", "0.0.0.0"):
        continue
    for d in parts[1:]:
        d = d.strip().lower().rstrip(".")
        if not d or d in SKIP or "." not in d:
            continue
        if not re.match(r"^[a-z0-9_.\-]+$", d):
            continue
        if d in seen:
            continue
        seen.add(d)
        doms.append(d)

with open(dst, "w", newline="\n") as f:
    f.write("# UZ901 去广告 hosts（来源：AdAway default blocklist, CC-BY 3.0）\n")
    for i in range(0, len(doms), 8):
        f.write("0.0.0.0 " + " ".join(doms[i:i + 8]) + "\n")
print("domains=%d bytes=%d -> %s" % (len(doms), os.path.getsize(dst), dst))
