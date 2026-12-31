#!/usr/bin/env bash
# build-mainline.sh - build the zx297520v3 mainline kernel (Dösinger tree) for
# RAM-booting on the UZ901 (32MB RAM, no UART available -> USB gadget console).
#
# What it does:
#   1. clones https://gitlab.com/stefandoesinger/zx297520-kernel (branch/commit KREF)
#   2. builds a custom initramfs from the tree's simple-initrd.cpio whose rcS
#      brings up a configfs gadget (ACM ttyGS0 + RNDIS usb0=192.168.5.1) and a
#      telnetd shell, so we can log in from Windows over USB RNDIS without UART.
#   3. config-dlink-dwr932m + tweaks: BLK_DEV_INITRD + INITRAMFS_SOURCE,
#      CMDLINE_FROM_BOOTLOADER (bootargs from U-Boot), CONFIGFS_FS,
#      USB_F_RNDIS/USB_CONFIGFS_RNDIS/USB_ETH_RNDIS, no DEBUG_INFO.
#   4. builds zImage + dtbs, packs zImage+dtb for every zx297520v3-*.dtb.
#
# Outputs in $OUT: zImage, Image, kernel+dtb-*.bin, dtbs/, initrd.cpio,
#                  .config, System.map, config-check.txt, source.txt, sizes.txt
set -euo pipefail

OUT="${OUT:-$PWD/out-mainline}"
WORK="${WORK:-$PWD/mainline-work}"
KREF="${KREF:-dlink}"
BOARD="${BOARD:-zte-k10}"
SRC_URL="${SRC_URL:-https://gitlab.com/stefandoesinger/zx297520-kernel.git}"
CROSS="${CROSS:-arm-linux-gnueabi-}"

mkdir -p "$OUT" "$WORK"
if [ ! -d "$WORK/src/.git" ]; then
  echo "== cloning $SRC_URL ($KREF)"
  rm -rf "$WORK/src"
  if ! git clone --depth 1 -b "$KREF" "$SRC_URL" "$WORK/src" 2>/dev/null; then
    mkdir -p "$WORK/src"
    git -C "$WORK/src" init -q
    git -C "$WORK/src" remote add origin "$SRC_URL"
    git -C "$WORK/src" fetch --depth 1 origin "$KREF"
    git -C "$WORK/src" checkout -q FETCH_HEAD
  fi
fi
SRC="$WORK/src"
git -C "$SRC" log -1 --format='commit %H %cs %s' | tee "$OUT/source.txt"

# ---- 0) board DTS overlay --------------------------------------------------
# Our own board DTS files live in this repo (scripts/kernel/dts) and are copied
# into the kernel tree on every build; the kernel repo itself stays untouched.
OVERLAY="${OVERLAY:-$(cd "$(dirname "$0")" && pwd)/dts}"
if [ -d "$OVERLAY" ]; then
  echo "== overlaying board DTS from $OVERLAY"
  for f in "$OVERLAY"/*.dts; do
    [ -e "$f" ] || continue
    b=$(basename "$f")
    n="${b%.dts}"
    cp -f "$f" "$SRC/arch/arm/boot/dts/zte/$b"
    grep -q "$n.dtb" "$SRC/arch/arm/boot/dts/zte/Makefile" || \
      echo "dtb-\$(CONFIG_SOC_ZX297520V3) += $n.dtb" >> "$SRC/arch/arm/boot/dts/zte/Makefile"
    echo "   + $b"
  done
fi

# ---- 1) custom initramfs --------------------------------------------------
echo "== building initramfs"
rm -rf "$WORK/initrd"
mkdir -p "$WORK/initrd"
# NOTE: the cpio contains char device nodes (dev/null, dev/tty...) which a
# non-root runner cannot mknod -> cpio exits 2 after extracting everything
# else.  Ignore that exit code and check busybox is there; devtmpfs provides
# /dev at boot anyway.
( cd "$WORK/initrd" && cpio -idmu --no-absolute-filenames < "$SRC/simple-initrd.cpio" >/dev/null 2>&1 || true )
ls -l "$WORK/initrd/bin/busybox" >/dev/null
rm -rf "$WORK/initrd/dev"
mkdir -p "$WORK/initrd/dev"
cat > "$WORK/initrd/etc/init.d/rcS" <<'EOF'
#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin

/bin/mount -t proc proc /proc 2>/dev/null
/bin/mount -t sysfs sysfs /sys 2>/dev/null
/bin/mount -t debugfs none /sys/kernel/debug 2>/dev/null
/bin/mount -t devtmpfs devtmpfs /dev 2>/dev/null
mkdir -p /dev/pts /dev/shm /tmp
/bin/mount -t devpts none /dev/pts -o mode=666,ptmxmode=666 2>/dev/null
chmod 1777 /tmp

echo "=== zx29 mainline initramfs ==="
cat /proc/version
cat /proc/cmdline

# --- LED heartbeat (UZ901 has no usable UART) --------------------------------
# All registered gpio-leds are toggled together: on the UZ901 the real LEDs
# are GPIO 123/124/125/127, which are covered by both the k10 and the uz901
# DTS.  3 slow blinks = init reached, 5 fast blinks = USB gadget is bound.
LEDS=$(ls /sys/class/leds/*/brightness 2>/dev/null)
led_all() { for l in $LEDS; do echo "$1" > "$l" 2>/dev/null; done; }
if [ -n "$LEDS" ]; then
  for i in 1 2 3; do led_all 1; sleep 0.3; led_all 0; sleep 0.3; done
fi

# configfs gadget: ACM (ttyGS0) + RNDIS (usb0)
/bin/mount -t configfs none /sys/kernel/config 2>/dev/null
G=/sys/kernel/config/usb_gadget/g1
if [ -d /sys/kernel/config/usb_gadget ]; then
  mkdir -p $G
  echo 0x1d6b > $G/idVendor
  echo 0x0104 > $G/idProduct
  echo 0x0100 > $G/bcdDevice
  echo 0x0200 > $G/bcdUSB
  mkdir -p $G/strings/0x409
  echo "0123456789" > $G/strings/0x409/serialnumber
  echo "zx29" > $G/strings/0x409/manufacturer
  echo "zx29 mainline gadget" > $G/strings/0x409/product
  mkdir -p $G/configs/c.1/strings/0x409
  echo "acm+rndis" > $G/configs/c.1/strings/0x409/configuration
  echo 250 > $G/configs/c.1/MaxPower
  mkdir -p $G/functions/acm.usb0
  mkdir -p $G/functions/rndis.usb0
  ln -sf $G/functions/acm.usb0 $G/configs/c.1/acm.usb0
  ln -sf $G/functions/rndis.usb0 $G/configs/c.1/rndis.usb0
  UDC=$(ls /sys/class/udc 2>/dev/null | head -1)
  if [ -n "$UDC" ]; then
    echo "$UDC" > $G/UDC
    echo "gadget bound to UDC $UDC"
  else
    echo "WARN: no UDC found"
  fi
else
  echo "WARN: configfs not mounted"
fi

ifconfig lo 127.0.0.1 2>/dev/null
sleep 2
ifconfig usb0 192.168.5.1 netmask 255.255.255.0 up 2>/dev/null
telnetd -l /bin/sh 2>/dev/null && echo "telnetd started on 192.168.5.1"

if [ -c /dev/ttyGS0 ]; then
  ( setsid sh -c 'exec sh -i </dev/ttyGS0 >/dev/ttyGS0 2>&1' & )
  echo "shell on /dev/ttyGS0 started"
fi
echo "gadget ready: usb0=192.168.5.1 (telnet) + ttyGS0 (shell)"
if [ -n "$LEDS" ]; then
  for i in 1 2 3 4 5; do led_all 1; sleep 0.12; led_all 0; sleep 0.12; done
fi

while true; do sleep 3600; done
EOF
chmod +x "$WORK/initrd/etc/init.d/rcS"
rm -f "$OUT/initrd.cpio"
( cd "$WORK/initrd" && find . -print0 | cpio --null -o -H newc > "$OUT/initrd.cpio" 2>/dev/null )
ls -l "$OUT/initrd.cpio"

# ---- 2) kernel config -----------------------------------------------------
echo "== configuring"
cp "$SRC/config-dlink-dwr932m" "$SRC/.config"
CFG="$SRC/scripts/config"
"$CFG" --file "$SRC/.config" \
  --enable  BLK_DEV_INITRD \
  --set-str INITRAMFS_SOURCE "$OUT/initrd.cpio" \
  --disable CMDLINE_FORCE \
  --disable CMDLINE_EXTEND \
  --enable  CMDLINE_FROM_BOOTLOADER \
  --set-str CMDLINE "console=ttyAMA0,921600 root=/dev/ram0 rw" \
  --enable  CONFIGFS_FS \
  --enable  USB_F_RNDIS \
  --enable  USB_CONFIGFS_RNDIS \
  --enable  USB_ETH_RNDIS \
  --disable DEBUG_INFO

make -C "$SRC" ARCH=arm CROSS_COMPILE="$CROSS" olddefconfig >/dev/null
grep -E '^(CONFIG_BLK_DEV_INITRD|CONFIG_INITRAMFS_SOURCE|CONFIG_CMDLINE=|CONFIG_CMDLINE_FROM_BOOTLOADER|CONFIG_CMDLINE_FORCE|CONFIG_CONFIGFS_FS|CONFIG_USB_F_RNDIS|CONFIG_USB_CONFIGFS_RNDIS|CONFIG_USB_ETH_RNDIS|CONFIG_ARM_APPENDED_DTB|CONFIG_DEBUG_INFO|CONFIG_MODULES|CONFIG_USB_CONFIGFS_ACM|CONFIG_USB_DWC2|CONFIG_USB_ETH)=' \
  "$SRC/.config" | tee "$OUT/config-check.txt"

# ---- 3) build -------------------------------------------------------------
echo "== building"
make -C "$SRC" -j"$(nproc)" ARCH=arm CROSS_COMPILE="$CROSS" zImage dtbs 2>&1 | tail -25

echo "== collecting outputs"
cp "$SRC/arch/arm/boot/zImage" "$OUT/zImage"
cp "$SRC/arch/arm/boot/Image" "$OUT/Image"
cp "$SRC/.config" "$OUT/.config"
cp "$SRC/System.map" "$OUT/System.map"
rm -rf "$OUT/dtbs"; mkdir -p "$OUT/dtbs"
cp "$SRC"/arch/arm/boot/dts/zte/zx297520v3-*.dtb "$OUT/dtbs/" 2>/dev/null || true
rm -f "$OUT"/kernel+dtb-*.bin
for d in "$OUT"/dtbs/*.dtb; do
  b=$(basename "$d" .dtb)
  cat "$OUT/zImage" "$d" > "$OUT/kernel+dtb-${b}.bin"
done
{
  echo "source: $(cat "$OUT/source.txt")"
  echo "gcc: $(${CROSS}gcc --version | head -1)"
  ls -l "$OUT/Image" "$OUT/zImage" "$OUT/initrd.cpio"
  echo "--- kernel+dtb sizes ---"
  ls -l "$OUT"/kernel+dtb-*.bin
  echo "--- decompressed Image fits below 0x21000000? (0x20008000 + Image <= 0x21000000) ---"
  sz=$(stat -c%s "$OUT/Image")
  echo "Image=$sz end=$(printf '0x%x' $((0x20008000 + sz))) limit=0x21000000"
} | tee "$OUT/sizes.txt"

if [ -n "${BOARD:-}" ] && [ -f "$OUT/kernel+dtb-zx297520v3-${BOARD}.bin" ]; then
  cp "$OUT/kernel+dtb-zx297520v3-${BOARD}.bin" "$OUT/kernel+dtb-default.bin"
  echo "default board: $BOARD"
fi
