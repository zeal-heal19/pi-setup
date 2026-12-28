"""
Write a ready-to-go Salah-e-Waqt SD card.

The card gets Raspberry Pi OS Lite (64-bit, 21 April 2026 - the release the
display setup was built and tested on) plus first-boot settings in the same
format Raspberry Pi Imager uses (cloud-init user-data / network-config /
meta-data). On first boot the Pi installs the display by itself: see
firstboot/salah-firstboot.sh.

Needs: Linux, passwordless sudo (true in the Chromebook Linux container),
xz, openssl, git.
"""
import json
import os
import secrets
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.request
import hashlib
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(HERE, "deployer-settings.json")
CACHE_DIR = os.path.join(HERE, "cache")

IMAGE = {
    "name": "Raspberry Pi OS Lite (64-bit) - 21 April 2026",
    "url": "https://downloads.raspberrypi.com/raspios_lite_arm64/images/"
           "raspios_lite_arm64-2026-04-21/2026-04-21-raspios-trixie-arm64-lite.img.xz",
    "sha256": "4cd31df026fd82243805a326dc0cafd7383f7e3d30c9413e7044d507aae281e2",
    "file": "lite-2026-04-21.img.xz",
}

DEFAULT_SETTINGS = {
    "pi_password": "",
    "hotspot_password": "",
    "smtp_sender": "",
    "smtp_password": "",
    "smtp_receiver": "",
    "display_repo": os.path.expanduser("~/display-analysis/repo"),
    "display_branch": "origin/master",
    "wifi_ssid": "salah-e-waqt",
    "wifi_country": "IN",
    "timezone": "Asia/Kolkata",
}


BUNDLE_NAME = "offline-2026-04-21"     # packages for IMAGE, built by offline/build-bundle.sh


class CardError(Exception):
    pass


# --------------------------------------------------------------- settings
def load_settings():
    s = dict(DEFAULT_SETTINGS)
    if os.path.exists(SETTINGS_PATH):
        with open(SETTINGS_PATH) as f:
            s.update(json.load(f))
    return s


def save_settings(new):
    s = load_settings()
    for k in DEFAULT_SETTINGS:
        if k in new and new[k] is not None:
            v = str(new[k]).strip()
            # empty password fields mean "keep the saved one"
            if v == "" and k in ("pi_password", "hotspot_password", "smtp_password"):
                continue
            s[k] = v
    fd, tmp = tempfile.mkstemp(dir=HERE, prefix=".settings-")
    with os.fdopen(fd, "w") as f:
        json.dump(s, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, SETTINGS_PATH)
    return s


def settings_summary():
    s = load_settings()
    out = {}
    for k, v in s.items():
        if k in ("pi_password", "hotspot_password", "smtp_password"):
            out[k] = "saved" if v else ""
        else:
            out[k] = v
    return out


# --------------------------------------------------------------- helpers
def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise CardError(f"{' '.join(cmd[:3])}... failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def sudo(*cmd):
    return run(["sudo", "-n", *cmd])


def check_sudo():
    r = subprocess.run(["sudo", "-n", "true"], capture_output=True)
    if r.returncode != 0:
        raise CardError("This computer needs passwordless sudo to write SD cards.")


def list_cards():
    """Removable USB/SD disks only - never the computer's own disk."""
    out = run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,MODEL,VENDOR,TRAN,RM,TYPE,LABEL,MOUNTPOINT"])
    cards = []
    for d in json.loads(out).get("blockdevices", []):
        if d.get("type") != "disk" or d["name"].startswith(("vd", "loop", "zram", "nvme", "mmcblk0")):
            continue
        if d.get("tran") != "usb" and not d.get("rm"):
            continue
        size = int(d.get("size") or 0)
        if size < 4 * 1024**3 or size > 512 * 1024**3:
            continue
        labels = [c.get("label") for c in d.get("children", []) if c.get("label")]
        cards.append({
            "dev": "/dev/" + d["name"],
            "size_gb": round(size / 1024**3, 1),
            "model": " ".join(x for x in [(d.get("vendor") or "").strip(), (d.get("model") or "").strip()] if x) or "SD card",
            "labels": labels,
            "current": describe_existing(d["name"], labels),
        })
    return cards


def describe_existing(name, labels):
    """If the card already holds a Salah-e-Waqt display, say which masjid."""
    if "rootfs" not in labels:
        return "empty or other data" if not labels else "has: " + ", ".join(labels)
    part = f"/dev/{name}2" if not name[-1].isdigit() else f"/dev/{name}p2"
    mnt = tempfile.mkdtemp(prefix="sw-peek-")
    try:
        if subprocess.run(["sudo", "-n", "mount", "-o", "ro,noload", part, mnt], capture_output=True).returncode != 0:
            return "Raspberry Pi OS"
        f = os.path.join(mnt, "home/pi/my-application/config/mosque-detail.json")
        if os.path.exists(f):
            try:
                d = json.load(open(f))
                return f"Salah-e-Waqt display: {d.get('mosque_name', '?')} ({d.get('mosque_code', '?')})"
            except Exception:
                return "Salah-e-Waqt display"
        return "Raspberry Pi OS"
    finally:
        subprocess.run(["sudo", "-n", "umount", mnt], capture_output=True)
        os.rmdir(mnt)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_image(progress):
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, IMAGE["file"])
    # reuse a copy downloaded earlier on this Chromebook
    other = os.path.expanduser("~/rpi-imager/cache/" + IMAGE["file"])
    if not os.path.exists(path) and os.path.exists(other):
        shutil.copyfile(other, path)
    if os.path.exists(path):
        progress("Checking the saved Raspberry Pi OS image...")
        if sha256_file(path) == IMAGE["sha256"]:
            return path
        os.remove(path)
    progress("Downloading Raspberry Pi OS Lite (about 550 MB)...")
    tmp = path + ".part"
    with urllib.request.urlopen(IMAGE["url"], timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total and time.time() - last > 2:
                progress(f"Downloading... {done * 100 // total}%")
                last = time.time()
    if sha256_file(tmp) != IMAGE["sha256"]:
        os.remove(tmp)
        raise CardError("Downloaded image failed its checksum. Try again.")
    os.replace(tmp, path)
    return path


def ensure_bundle(progress, settings):
    """The offline packages for IMAGE (built once, ~400 MB). Rebuilt when the
    display app's Python requirements change."""
    image = ensure_image(progress)
    req = run(["git", "-C", settings["display_repo"], "show",
               settings["display_branch"] + ":requirments.txt"])
    for base in (CACHE_DIR, os.path.expanduser("~/rpi-imager/cache")):
        b = os.path.join(base, BUNDLE_NAME)
        if os.path.exists(os.path.join(b, "debs", "Packages")):
            try:
                same = open(os.path.join(b, "requirements.txt")).read() == req
            except OSError:
                same = False
            if same:
                return b
    b = os.path.join(CACHE_DIR, BUNDLE_NAME)
    os.makedirs(CACHE_DIR, exist_ok=True)
    reqf = os.path.join(CACHE_DIR, "requirements.txt")
    with open(reqf, "w") as f:
        f.write(req)
    progress("Downloading the offline packages (first time only, about 400 MB, 5 minutes)...", 0)
    p = subprocess.Popen(["sudo", "-n", os.path.join(HERE, "offline", "build-bundle.sh"), image, b, reqf],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for line in p.stdout:
        tail = (tail + [line.rstrip()])[-15:]
        m = re.match(r"Get:(\d+) ", line)
        if m:
            progress(f"Downloading the offline packages... {m.group(1)} files", None)
        elif line.startswith("== "):
            progress("Offline packages: " + line[3:].strip(), None)
    if p.wait() != 0:
        raise CardError("Could not build the offline packages:\n" + "\n".join(tail))
    return b


def yaml_str(v):
    return json.dumps(str(v), ensure_ascii=False)   # JSON strings are valid YAML


def register_display(username, settings, progress):
    """Tell the cloud this masjid has a display, so its Moazzam can get display
    updates. Not fatal: it can also be added on the super admin Display updates page."""
    url = settings.get("update_url", "https://us-central1-salah-e-waqt-mobile.cloudfunctions.net/displayUpdate")
    keyfile = os.path.expanduser(settings.get("publish_key_file", "~/.config/salah-display-signing/publish.key"))
    try:
        with open(keyfile) as f:
            key = f.read().strip()
        req = urllib.request.Request(url + "?action=register", method="POST",
                                     data=json.dumps({"username": username}).encode(),
                                     headers={"Content-Type": "application/json", "X-Publish-Key": key})
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()
        progress("Registered the display for app updates")
    except Exception as e:  # noqa: BLE001
        progress(f"Could not register the display for app updates ({e}); add it on the super admin page")


def recovery_code():
    """Easy to read out on the phone: no 0/O or 1/I/L."""
    abc = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))


def shell_env(values):
    return "".join(f"{k}={shlex.quote(str(v))}\n" for k, v in values.items())


# --------------------------------------------------------------- validation
def validate(form, settings):
    def need(key, label):
        v = str(form.get(key, "")).strip()
        if not v:
            raise CardError(f"Please fill in: {label}")
        return v
    data = {
        "mosque_name": need("mosque_name", "Masjid name"),
        "mosque_code": need("mosque_code", "Masjid code"),
        "admin_user": need("admin_user", "App username"),
        "admin_password": need("admin_password", "App password"),
        "connect_key": str(form.get("connect_key", "")).strip(),
    }
    try:
        lat = float(need("latitude", "Latitude"))
        lon = float(need("longitude", "Longitude"))
    except ValueError:
        raise CardError("Latitude and longitude must be numbers, e.g. 21.183780")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise CardError("Latitude/longitude out of range")
    data["latitude"], data["longitude"] = lat, lon
    if not settings.get("pi_password"):
        raise CardError("Set the Pi password in Settings first")
    if len(settings.get("hotspot_password", "")) < 8:
        raise CardError("Set the my-hotspot password (8+ characters) in Settings first")
    if not os.path.isdir(os.path.join(settings["display_repo"], ".git")):
        raise CardError(f"Display app repository not found at {settings['display_repo']}")
    return data


# --------------------------------------------------------------- building the card
def build_payload(data, settings, progress):
    """Folder that goes onto the card as /boot/firmware/salah-setup."""
    d = tempfile.mkdtemp(prefix="sw-payload-")
    os.chmod(d, 0o700)
    progress("Packing the latest display app...")
    repo = settings["display_repo"]
    subprocess.run(["git", "-C", repo, "fetch", "-q", "origin"], capture_output=True, timeout=120)
    ref = settings["display_branch"]
    rev = run(["git", "-C", repo, "rev-parse", "--short", ref]).strip()
    # Same version number the app-carried updates use, so the display knows
    # which updates are newer than what this card installs.
    day = run(["git", "-C", repo, "show", "-s", "--format=%cd", "--date=format:%Y.%m.%d", ref]).strip()
    count = run(["git", "-C", repo, "rev-list", "--count", ref]).strip()
    run(["git", "-C", repo, "archive", "--format=tar.gz", f"--add-virtual-file=VERSION:{day}-{count}\n",
         "-o", os.path.join(d, "app.tar.gz"), ref])
    shutil.copy(os.path.join(HERE, "pi-setup.sh"), d)
    shutil.copy(os.path.join(HERE, "firstboot", "salah-firstboot.sh"), d)
    shutil.copy(os.path.join(HERE, "firstboot", "salah-firstboot.service"), d)
    for f in ("offline-apt.sh", "salah-online-tasks.sh"):
        shutil.copy(os.path.join(HERE, "firstboot", f), d)
    shutil.copytree(os.path.join(HERE, "firstboot", "screen"), os.path.join(d, "screen"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    now = time.time()
    env = {
        "MOSQUE_NAME": data["mosque_name"],
        "MOSQUE_LAT": data["latitude"],
        "MOSQUE_LON": data["longitude"],
        "MOSQUE_CODE": data["mosque_code"],
        "ADMIN_USERNAME": data["admin_user"],
        "ADMIN_PASSWORD": data["admin_password"],
        "HOTSPOT_PASSWORD": settings["hotspot_password"],
        "SMTP_SENDER": settings.get("smtp_sender", ""),
        "SMTP_PASSWORD": settings.get("smtp_password", ""),
        "SMTP_RECEIVER": settings.get("smtp_receiver", ""),
        "WIFI_SSID": settings["wifi_ssid"],
        "PI_VERSION": "4",
        "APP_VERSION": f"{ref.replace('origin/', '')} · {rev}",
        "CARD_WRITTEN": time.strftime("%-d %b, %-I:%M %p", time.localtime(now)),
        "CARD_WRITTEN_EPOCH": str(int(now)),
        "OFFLINE_DIR": "/opt/salah-offline",
        # This display's own recovery code (replaces the old shared master
        # password); sent in the setup email.
        "RECOVERY_CODE": recovery_code(),
    }
    with open(os.path.join(d, "setup.env"), "w") as f:
        f.write(shell_env(env))
    register_display(data["admin_user"], settings, progress)
    # Key that opens encrypted display updates (root-only on the Pi)
    bkey = os.path.expanduser(settings.get("bundle_key_file", "~/.config/salah-display-signing/bundle.key"))
    if not os.path.isfile(bkey):
        raise RuntimeError(f"No display update key at {bkey}")
    shutil.copy(bkey, os.path.join(d, "bundle.key"))
    os.chmod(os.path.join(d, "bundle.key"), 0o600)
    if data["connect_key"]:
        with open(os.path.join(d, "connect.key"), "w") as f:
            f.write(data["connect_key"] + "\n")
    return d, f"{ref} ({rev})"


def hostname_for(mosque_code):
    """A name of its own for each display (shown in Pi Connect), from the
    masjid code: SW-MASJID-009 -> sw-masjid-009."""
    h = re.sub(r"[^a-z0-9]+", "-", str(mosque_code).lower()).strip("-")
    if not h or h == "sw":
        return "mysystem"
    if not h.startswith("sw-"):
        h = "sw-" + h
    return h[:63].rstrip("-")


def user_data(settings, hostname="mysystem"):
    pw_hash = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=settings["pi_password"],
                             capture_output=True, text=True, check=True).stdout.strip()
    install = ("install -m 0755 /boot/firmware/salah-setup/salah-firstboot.sh /usr/local/sbin/salah-firstboot.sh"
               " && install -m 0644 /boot/firmware/salah-setup/salah-firstboot.service /etc/systemd/system/"
               " && systemctl daemon-reload && systemctl enable salah-firstboot.service"
               " && systemctl start --no-block salah-firstboot.service")
    lines = [
        "#cloud-config",
        "manage_resolv_conf: false",
        "",
        f'hostname: "{hostname}"',
        "manage_etc_hosts: true",
        "",
        f"timezone: {yaml_str(settings['timezone'])}",
        "keyboard:",
        "  model: pc105",
        '  layout: "us"',
        "user:",
        '  name: "pi"',
        "  shell: /bin/bash",
        "  lock_passwd: false",
        f"  passwd: {yaml_str(pw_hash)}",
        "  sudo: ALL=(ALL) NOPASSWD:ALL",
        "",
        "ssh_pwauth: true",
        "",
        "# keep cloud-init's messages in its log, off the TV",
        "output:",
        '  all: ">> /var/log/cloud-init-output.log"',
        "no_ssh_fingerprints: true",
        "",
        "runcmd:",
        "  - [ systemctl, enable, --now, ssh ]",
        "  - [ rfkill, unblock, wifi ]",
        f"  - [ sh, -c, {yaml_str(install)} ]",
        "",
    ]
    return "\n".join(lines)


def network_config(settings):
    return "\n".join([
        "network:",
        "  version: 2",
        "  ethernets:",
        "    eth0:",
        "      dhcp4: true",
        "      dhcp6: true",
        "      optional: true",
        "  wifis:",
        "    wlan0:",
        "      dhcp4: true",
        f"      regulatory-domain: {yaml_str(settings['wifi_country'].upper())}",
        "      access-points:",
        f"        {yaml_str(settings['wifi_ssid'])}:",
        "          auth:",
        "            key-management: none",
        "      optional: true",
        "",
    ])


def copy_bundle(dev, bundle, progress):
    """Grow the card's system partition to the whole card and put the offline
    packages in /opt/salah-offline."""
    progress("Making room on the card...", 99)
    parts = [l.split()[0] for l in run(["lsblk", "-ln", "-o", "NAME,TYPE", dev]).splitlines()
             if l.split()[-1] == "part"]
    if len(parts) < 2:
        raise CardError("Could not find the card's system partition.")
    root = "/dev/" + parts[1]
    subprocess.run(["sudo", "-n", "sh", "-c", f"echo ',+' | sfdisk -q --no-reread -N 2 {shlex.quote(dev)}"],
                   capture_output=True)
    subprocess.run(["sudo", "-n", "partx", "-u", dev], capture_output=True)
    subprocess.run(["sudo", "-n", "blockdev", "--rereadpt", dev], capture_output=True)
    time.sleep(2)
    subprocess.run(["sudo", "-n", "e2fsck", "-pf", root], capture_output=True)
    r = subprocess.run(["sudo", "-n", "resize2fs", root], capture_output=True, text=True)
    if r.returncode != 0:
        raise CardError("Could not enlarge the card's system partition: " + r.stderr.strip()[-300:])
    mnt = tempfile.mkdtemp(prefix="sw-root-")
    sudo("mount", root, mnt)
    try:
        progress("Copying the offline packages to the card (about 400 MB)...", 99)
        dest = os.path.join(mnt, "opt", "salah-offline")
        sudo("rm", "-rf", dest)
        sudo("mkdir", "-p", dest)
        for sub in ("debs", "wheels"):
            sudo("cp", "-r", os.path.join(bundle, sub), dest + "/")
        for f in ("packages.txt", "requirements.txt", "image.txt"):
            if os.path.exists(os.path.join(bundle, f)):
                sudo("cp", os.path.join(bundle, f), dest + "/")
        sudo("chown", "-R", "root:root", dest)
        sudo("sync")
        n = len([x for x in os.listdir(os.path.join(bundle, "debs")) if x.endswith(".deb")])
        got = run(["sudo", "-n", "sh", "-c", f"ls {shlex.quote(dest)}/debs | grep -c '\\.deb$'"]).strip()
        if str(n) != got or not os.path.exists(os.path.join(mnt, "opt/salah-offline/debs/Packages")):
            raise CardError(f"Copying the offline packages failed ({got} of {n}).")
    finally:
        subprocess.run(["sudo", "-n", "umount", mnt], capture_output=True)
        os.rmdir(mnt)


def write_card(dev, form, progress):
    """Generator-free worker: calls progress(msg, pct=None). Raises CardError."""
    check_sudo()
    settings = load_settings()
    data = validate(form, settings)
    cards = {c["dev"]: c for c in list_cards()}
    if dev not in cards:
        raise CardError("That card is no longer connected. Refresh the list.")

    image = ensure_image(progress)
    bundle = ensure_bundle(progress, settings)
    payload, app_version = build_payload(data, settings, progress)
    try:
        # unmount anything ChromeOS/Linux mounted from the card
        for p in run(["lsblk", "-ln", "-o", "NAME,MOUNTPOINT", dev]).splitlines():
            parts = p.split(None, 1)
            if len(parts) == 2 and parts[1].strip():
                subprocess.run(["sudo", "-n", "umount", "/dev/" + parts[0]], capture_output=True)

        total = int(run(["xz", "--robot", "-l", image]).splitlines()[-1].split("\t")[4])
        progress("Writing Raspberry Pi OS to the card...", 0)
        cmd = f"xz -dc {shlex.quote(image)} | dd of={shlex.quote(dev)} bs=4M iflag=fullblock oflag=direct status=progress"
        p = subprocess.Popen(["sudo", "-n", "sh", "-c", "set -o pipefail 2>/dev/null; " + cmd],
                             stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
        buf, last = b"", 0
        while True:
            ch = p.stderr.read(1)
            if not ch:
                break
            if ch in b"\r\n":
                line = buf.decode(errors="replace"); buf = b""
                tok = line.split(" ", 1)[0]
                if tok.isdigit() and time.time() - last > 1.5:
                    pct = min(99, int(tok) * 100 // total)
                    progress(f"Writing Raspberry Pi OS to the card... {pct}%", pct)
                    last = time.time()
            else:
                buf += ch
        if p.wait() != 0:
            raise CardError("Writing the card failed. Is it write-protected or damaged?")
        sudo("sync")
        progress("Adding the masjid settings to the card...", 99)
        subprocess.run(["sudo", "-n", "blockdev", "--rereadpt", dev], capture_output=True)
        time.sleep(2)
        boot = None
        for _ in range(20):
            parts = [l.split()[0] for l in run(["lsblk", "-ln", "-o", "NAME,TYPE", dev]).splitlines()
                     if l.split()[-1] == "part"]
            if parts and os.path.exists("/dev/" + parts[0]):
                boot = "/dev/" + parts[0]
                break
            time.sleep(0.5)
        if not boot:
            raise CardError("Could not find the card's boot partition after writing.")
        mnt = tempfile.mkdtemp(prefix="sw-boot-")
        sudo("mount", "-t", "vfat", "-o", f"uid={os.getuid()},gid={os.getgid()},umask=077", boot, mnt)
        try:
            if not os.path.exists(os.path.join(mnt, "cmdline.txt")):
                raise CardError("The card's boot partition looks wrong after writing.")
            instance = f"salah-e-waqt-{int(time.time() * 1000)}"
            with open(os.path.join(mnt, "user-data"), "w") as f:
                f.write(user_data(settings, hostname_for(data["mosque_code"])))
            with open(os.path.join(mnt, "network-config"), "w") as f:
                f.write(network_config(settings))
            with open(os.path.join(mnt, "meta-data"), "w") as f:
                f.write(f"instance-id: {instance}\n")
            cmdline_path = os.path.join(mnt, "cmdline.txt")
            cmdline = open(cmdline_path).read().strip()
            cmdline += f" ds=nocloud;i={instance} cfg80211.ieee80211_regdom={settings['wifi_country'].upper()}"
            # a clean TV: no boot messages or blinking cursor behind the setup screen
            for opt in ("quiet", "loglevel=3", "systemd.show_status=false", "vt.global_cursor_default=0"):
                if opt not in cmdline.split():
                    cmdline += " " + opt
            with open(cmdline_path, "w") as f:
                f.write(cmdline + "\n")
            shutil.copytree(payload, os.path.join(mnt, "salah-setup"))
            os.sync()
            # check what we wrote
            need = ["user-data", "network-config", "meta-data", "salah-setup/setup.env", "salah-setup/bundle.key",
                    "salah-setup/app.tar.gz", "salah-setup/pi-setup.sh",
                    "salah-setup/salah-firstboot.sh", "salah-setup/salah-firstboot.service",
                    "salah-setup/offline-apt.sh", "salah-setup/salah-online-tasks.sh",
                    "salah-setup/screen/screen.py", "salah-setup/screen/fonts/Inter-Bold.ttf",
                    "salah-setup/screen/img/qr.png"]
            missing = [n for n in need if not os.path.exists(os.path.join(mnt, n))]
            if missing:
                raise CardError("Missing on card: " + ", ".join(missing))
        finally:
            subprocess.run(["sudo", "-n", "umount", mnt], capture_output=True)
            os.rmdir(mnt)
        sudo("sync")
        copy_bundle(dev, bundle, progress)
        progress("Card ready", 100)
        return {"app_version": app_version, "connect": bool(data["connect_key"]),
                "mosque_name": data["mosque_name"], "mosque_code": data["mosque_code"]}
    finally:
        shutil.rmtree(payload, ignore_errors=True)
