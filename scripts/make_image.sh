#!/bin/sh
# 把 overlay/ 与编译好的小工具叠加到一份已解包的 rootfs 目录，打包成可刷写的 rootfs 镜像。
#
# 用法:
#   sh scripts/make_image.sh <base_rootfs_dir> <tools_dir> <out_dir>
#     base_rootfs_dir : 用 unsquashfs 解出的原厂 rootfs 目录（需含 /bin/busybox /etc/rc /sbin/zte_ufi）
#     tools_dir       : build-tools.sh 的输出目录（含 uz901-http、swapon）
#     out_dir         : 输出目录（rootfs_new.bin、rootfs_flash.bin、pseudo.txt）
#
# 环境变量:
#   MKSQUASHFS : mksquashfs 可执行文件路径（默认 PATH 中的 mksquashfs）
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
BASE=$1
TOOLS=$2
OUTDIR=$3
[ -n "$BASE" ] && [ -n "$TOOLS" ] && [ -n "$OUTDIR" ] || { echo "usage: $0 <base_rootfs_dir> <tools_dir> <out_dir>"; exit 1; }
MKSQUASHFS=${MKSQUASHFS:-mksquashfs}
mkdir -p "$OUTDIR"
WORK="$OUTDIR/rootfs_work"
rm -rf "$WORK"
cp -a "$BASE" "$WORK"

# 1) 叠加文件（覆盖同路径）
cp -a "$ROOT/overlay/." "$WORK/"
# 2) 编译产物
cp "$TOOLS/uz901-http" "$WORK/usr/bin/uz901-http"
cp "$TOOLS/swapon" "$WORK/sbin/swapon"
cp "$TOOLS/uz901d" "$WORK/usr/bin/uz901d"
chmod 755 "$WORK/usr/bin/uz901-http" "$WORK/usr/bin/uz901d" "$WORK/sbin/swapon" "$WORK/usr/bin/uz901" \
          "$WORK/usr/sbin/wb-boot.sh" "$WORK/usr/sbin/wb-uz901.sh" "$WORK/sbin/swapoff"
# 3) profile 追加别名（幂等）
if ! grep -q "uz901" "$WORK/etc/profile" 2>/dev/null; then
    printf "\n# --- uz901 toolbox ---\nalias st='uz901 status'\n" >> "$WORK/etc/profile"
fi

# 4) 三文件哈希自检（内核 verify_app 会校验，必须与原厂一致）
echo "== verify_app 三文件 SHA256 =="
sha256sum "$WORK/bin/busybox" "$WORK/etc/rc" "$WORK/sbin/zte_ufi"

# 5) 生成伪文件 + mksquashfs（参数与原厂 rootfs 一致：squashfs4 + xz + armthumb BCJ）
python3 "$ROOT/scripts/gen_pseudo.py" "$WORK" "$OUTDIR/pseudo.txt"
"$MKSQUASHFS" "$WORK" "$OUTDIR/rootfs_new.bin" -noappend -comp xz -b 262144 -Xbcj armthumb \
    -all-root -no-xattrs -always-use-fragments -pf "$OUTDIR/pseudo.txt" -no-progress
# 6) 补零到分区大小
python3 "$ROOT/scripts/pad_image.py" "$OUTDIR/rootfs_new.bin" "$OUTDIR/rootfs_flash.bin"
