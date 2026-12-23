#!/bin/bash
# Builds the offline package bundle for one Pi OS image, on an arm64 Linux machine
# (the Chromebook). Opens the image in a chroot, so the bundle matches exactly
# what that image is missing. Output: <out>/debs (+Packages index) and <out>/wheels.
# Usage: sudo build-bundle.sh <image.img.xz> <out-dir> <requirements.txt>
set -euo pipefail
IMG_XZ=$1; OUT=$2; REQ=$3
PKGS="python3 python3-pip python3-venv python3-dev chromium unclutter feh x11-xserver-utils xorg lightdm network-manager wireless-tools git curl vim xdotool matchbox-window-manager xautomation openbox cec-utils i2c-tools util-linux-extra python3-pil fonts-dejavu-core"
WORK=$(mktemp -d "${OUT%/}.work.XXXX")
ROOT=$WORK/root; LOOP=""
cleanup() {
  set +e
  for m in var/cache/apt/archives boot/firmware dev/pts dev proc sys; do umount "$ROOT/$m" 2>/dev/null; done
  umount "$ROOT" 2>/dev/null
  [ -n "$LOOP" ] && losetup -d "$LOOP"
  rm -rf "$WORK"
}
trap cleanup EXIT
echo "== unpacking image"; xz -dc "$IMG_XZ" > "$WORK/base.img"
LOOP=$(losetup -P --show -f "$WORK/base.img")
mkdir -p "$ROOT"; mount "${LOOP}p2" "$ROOT"; mount "${LOOP}p1" "$ROOT/boot/firmware"
for m in dev dev/pts proc sys; do mount --bind /$m "$ROOT/$m"; done
# the image's own disk is too small for ~400 MB of downloads: keep them on the host
mkdir -p "$WORK/archives/partial"; mount --bind "$WORK/archives" "$ROOT/var/cache/apt/archives"
cp /etc/resolv.conf "$ROOT/etc/resolv.conf.salah"
mv "$ROOT/etc/resolv.conf" "$ROOT/etc/resolv.conf.orig" 2>/dev/null || true
cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
echo "== image free space"; df -h "$ROOT" | tail -1
echo "== apt update (in image)"
chroot "$ROOT" apt-get update -q
echo "== downloading packages"
chroot "$ROOT" bash -c "rm -f /var/cache/apt/archives/*.deb; DEBIAN_FRONTEND=noninteractive apt-get install -y -q --download-only $PKGS"
rm -rf "$OUT"; mkdir -p "$OUT/debs" "$OUT/wheels"
cp "$WORK"/archives/*.deb "$OUT/debs/"
echo "== python wheels"
cp "$REQ" "$ROOT/tmp/req.txt"
chroot "$ROOT" bash -c "python3 -m venv /tmp/v 2>/dev/null || { echo 'venv module missing in image; using pip from bundle later'; exit 3; }; /tmp/v/bin/pip download -q -d /tmp/wheels pip -r /tmp/req.txt" || RC=$?
if [ "${RC:-0}" = 3 ]; then
  # python3-venv isn't in the image yet: install it from the downloaded debs inside the throwaway chroot
  chroot "$ROOT" bash -c "DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv python3-pip >/dev/null && python3 -m venv /tmp/v && /tmp/v/bin/pip download -q -d /tmp/wheels pip -r /tmp/req.txt"
fi
cp "$ROOT"/tmp/wheels/* "$OUT/wheels/"
echo "== index"
( cd "$OUT/debs" && dpkg-scanpackages -m . /dev/null > Packages 2>/dev/null && gzip -kf Packages )
echo "$PKGS" > "$OUT/packages.txt"
cp "$REQ" "$OUT/requirements.txt"
basename "$IMG_XZ" > "$OUT/image.txt"
mv "$ROOT/etc/resolv.conf.orig" "$ROOT/etc/resolv.conf" 2>/dev/null || true
echo "== done: $(ls "$OUT/debs" | grep -c deb) debs, $(ls "$OUT/wheels" | wc -l) wheels, $(du -sh "$OUT" | cut -f1)"
chown -R "${SUDO_UID:-0}:${SUDO_GID:-0}" "$OUT"
