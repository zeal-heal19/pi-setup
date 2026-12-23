#!/bin/bash
# Proves the bundle is complete: on a fresh copy of the image, with NO network
# (unshare -n), install every package and Python wheel from the bundle only.
# Usage: sudo test-offline-install.sh <image.img.xz> <bundle-dir> <requirements.txt>
set -euo pipefail
IMG_XZ=$1; B=$2; REQ=$3
WORK=$(mktemp -d /var/tmp/salah-offline-test.XXXX); ROOT=$WORK/root; LOOP=""
cleanup() { set +e; for m in opt/salah-offline dev/pts dev proc sys boot/firmware; do umount "$ROOT/$m" 2>/dev/null; done; umount "$ROOT"; [ -n "$LOOP" ] && losetup -d "$LOOP"; rm -rf "$WORK"; }
trap cleanup EXIT
xz -dc "$IMG_XZ" > "$WORK/base.img"
truncate -s +3G "$WORK/base.img"               # room to install, like the real card after resize
LOOP=$(losetup -P --show -f "$WORK/base.img")
echo ",+" | sfdisk -q -N 2 "$LOOP" >/dev/null 2>&1 || true; partx -u "$LOOP"; e2fsck -pf "${LOOP}p2" >/dev/null || true; resize2fs "${LOOP}p2" >/dev/null
mkdir -p "$ROOT"; mount "${LOOP}p2" "$ROOT"; mount "${LOOP}p1" "$ROOT/boot/firmware"
for m in dev dev/pts proc sys; do mount --bind /$m "$ROOT/$m"; done
mkdir -p "$ROOT/opt/salah-offline"; mount --bind "$B" "$ROOT/opt/salah-offline"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"; chmod 755 "$ROOT/usr/sbin/policy-rc.d"
cp "$(cd "$(dirname "$0")/.." && pwd)/firstboot/offline-apt.sh" "$ROOT/tmp/"
cp "$REQ" "$ROOT/tmp/req.txt"
echo "== installing with networking switched off"
unshare -n chroot "$ROOT" bash -c '
set -e
ip link 2>/dev/null | grep -c "state UP" || true
curl -s --max-time 5 https://deb.debian.org >/dev/null && { echo "NETWORK STILL ON - test invalid"; exit 9; } || echo "confirmed: no network"
bash /tmp/offline-apt.sh on /opt/salah-offline
apt-get update 2>&1 | tail -2
DEBIAN_FRONTEND=noninteractive apt-get install -y -o Dpkg::Options::=--force-confold -o Dpkg::Options::=--force-confdef $(cat /opt/salah-offline/packages.txt) 2>&1 | grep -E "newly installed|^E:|error" || true
for p in $(cat /opt/salah-offline/packages.txt); do dpkg -s $p >/dev/null 2>&1 || { echo "MISSING $p"; exit 3; }; done
echo "all apt packages installed"
python3 -m venv /tmp/venv && /tmp/venv/bin/pip install -q --no-index --find-links /opt/salah-offline/wheels --upgrade pip && /tmp/venv/bin/pip install -q --no-index --find-links /opt/salah-offline/wheels -r /tmp/req.txt && echo "all python packages installed"
python3 -c "import PIL; print(\"PIL\", PIL.__version__)"
bash /tmp/offline-apt.sh off
command -v chromium cec-client i2cdetect hwclock xdotool openbox lightdm | wc -l
'
echo "== OFFLINE INSTALL TEST PASSED"
