#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_ring.py <usklog.bin> <out.txt> - parse ZXD1 frames, dump one full ring pass."""
import re, sys

HDR = re.compile(rb"ZXD1 p=(\d+) it=(\d+) head=(\d+) tail=(\d+) sent=(\d+) ws=(\d+) wa=(\d+) da=(\d+) sp=(\d+) oc=(\d+) wpe=(\d+) pu=(\d+) su=(\d+)\n")

def main():
    data = open(sys.argv[1], 'rb').read()
    frames = []
    pos = 0
    while True:
        i = data.find(b"ZXD1 p=", pos)
        if i < 0:
            break
        m = HDR.match(data, i)
        if not m:
            pos = i + 4
            continue
        p, it, head, tail, sent = (int(m.group(k)) for k in (1, 2, 3, 4, 5))
        n = head - tail
        start = m.end()
        if start + n > len(data):
            break
        frames.append((p, it, head, tail, sent, start, n))
        pos = start + n
    print("frames:", len(frames))
    if not frames:
        return
    full = [f for f in frames if f[3] == 0]
    print("tail==0 frames:", len(full), "max head:", max(f[2] for f in frames), "max head(tail==0):", max((f[2] for f in full), default=0))
    best = max(full, key=lambda f: f[2]) if full else max(frames, key=lambda f: f[2])
    print("best: p=%d it=%d head=%d tail=%d sent=%d len=%d" % best[:5] + (best[6],) if False else "best: p=%d it=%d head=%d tail=%d sent=%d len=%d" % (best[0], best[1], best[2], best[3], best[4], best[6]))
    payload = data[best[5]:best[5] + best[6]]
    open(sys.argv[2], 'wb').write(payload)
    # also dump the first pass (p=1, tail==0) for comparison
    print("wrote", sys.argv[2], len(payload))

if __name__ == '__main__':
    main()
