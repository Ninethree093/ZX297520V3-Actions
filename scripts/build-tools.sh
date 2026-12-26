#!/bin/sh
# 用 zig 自带的 musl 交叉编译 UZ901 的两个小工具（armv7 软浮点，Cortex-A53 r0p4 运行在 AArch32、无 VFP/NEON）
# 用法: ZIG=/path/to/zig sh scripts/build-tools.sh [输出目录，默认 build]
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-$ROOT/build}
ZIG=${ZIG:-zig}
mkdir -p "$OUT"
CC="$ZIG cc"
CFLAGS="-target arm-linux-musleabi -Os -static -s"
$CC $CFLAGS -o "$OUT/uz901-http" "$ROOT/src/uz901-http.c"
$CC $CFLAGS -o "$OUT/swapon" "$ROOT/src/swapon.c"
$CC $CFLAGS -o "$OUT/uz901d" "$ROOT/src/uz901d.c"
chmod 755 "$OUT/uz901-http" "$OUT/swapon" "$OUT/uz901d"
ls -l "$OUT/uz901-http" "$OUT/swapon" "$OUT/uz901d"
