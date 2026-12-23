#!/usr/bin/env python3
"""Salah-e-Waqt first-boot setup screen.

Draws the setup progress straight onto the TV (Linux framebuffer /dev/fb0),
so it works before any desktop or browser is installed. Needs only Python 3
and Pillow (python3-pil, installed from the card first).

It reads what the setup runner writes to /run/salah-setup/:
  mode       installing | internet | error | finishing
  stages     one line per step started: "<step-id> <unix-time>"
  inet-email, inet-connect, inet-clock   waiting | running | done | failed | skipped
  online     exists while the Pi has internet
  deadline   unix time when the internet wait gives up
  error      the step that failed
and /var/log/salah-setup.log for package counts and the latest lines.

  screen.py                 run on the Pi (redraws every second)
  screen.py --demo MODE OUT render a sample PNG (installing|internet|error|finishing)
"""
import os, re, sys, time, json, shlex, math, glob

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = "/run/salah-setup"
LOG = "/var/log/salah-setup.log"
ENV = os.environ.get("SALAH_ENV", "/run/salah-setup/screen.env")
W, H = 1920, 1080

# Salah-e-Waqt app theme (lib/theme/app_colors.dart): slate background, gold accent, white text
BG_TOP = (42, 45, 62); BG_BOTTOM = (33, 35, 48)          # #2A2D3E -> #212330
BG = (38, 40, 55)                                         # middle of the gradient
def _mix(a, alpha):                                       # white at alpha over BG
    return tuple(int(c + (255 - c) * alpha) for c in a)
GOLD = (212, 175, 55)                                     # #D4AF37
CREAM = (255, 255, 255); SOFT = _mix(BG, 0.80); MUTED = _mix(BG, 0.70); DIM = _mix(BG, 0.55)
PANEL = _mix(BG, 0.08); ACTIVE = _mix(BG, 0.14); RING = _mix(BG, 0.20)
RED = (229, 72, 77); REDBG = (74, 21, 24)

# step id, label, rough seconds on a Pi 4 (used for the percentage and time left)
STEPS = [
    ("check",    "Check the card",                         15),
    ("packages", "System packages (Chromium, WiFi)", 600),
    ("clone",    "Copy display app",                       20),
    ("python",   "Python packages",                        60),
    ("mosque",   "Masjid settings",                        5),
    ("network",  "Display WiFi (my-hotspot)",              30),
    ("security", "Security",                               20),
    ("rtc",      "Clock module",                           20),
    ("kiosk",    "Kiosk screen",                           40),
    ("tv",       "Lock to this TV",                        15),
    ("internet", "Internet: email, Pi Connect, clock",     0),
    ("restart",  "Restart",                                0),
]
IDS = [s[0] for s in STEPS]
DETAIL = {
    "check": "Checking the files on the card",
    "packages": "Installing from the card. No internet needed",
    "clone": "Copying the display app to the Pi",
    "python": "Installing the display server's Python packages",
    "network": "Setting up the my-hotspot WiFi for the app",
    "security": "Turning off what the display doesn't need",
    "rtc": "Looking for the DS3231 clock module",
    "kiosk": "Setting up the full-screen timetable",
    "mosque": "Saving the masjid name and location",
    "tv": "Locking the display to this TV",
}

_fonts = {}
def F(size, weight="Regular"):
    k = (size, weight)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(os.path.join(HERE, "fonts", "Inter-%s.ttf" % weight), size)
    return _fonts[k]

def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default

def load_env():
    env = {}
    for line in read(ENV).splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            try:
                v = " ".join(shlex.split(v))
            except ValueError:
                pass
            env[k.strip()] = v
    return env

# ---------------------------------------------------------------- live facts
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

def log_lines(n=4000):
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 400000))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [ANSI.sub("", l).rstrip() for l in data.splitlines()][-n:]

def stage_times():
    out = []
    for line in read(os.path.join(RUN, "stages")).splitlines():
        p = line.split()
        if len(p) == 2 and p[0] in IDS:
            out.append((p[0], float(p[1])))
    return out

def package_progress(lines):
    """(done, total) for the apt step, from apt's own output."""
    total = done = 0
    for l in lines:
        m = re.search(r"(\d+) upgraded, (\d+) newly installed", l)
        if m:
            total = int(m.group(1)) + int(m.group(2)); done = 0
        elif l.startswith("Setting up "):
            done += 1
    return done, total

def pip_progress(lines):
    total = done = 0
    for l in lines:
        if "Processing ./" in l or "Processing /" in l or l.startswith("Collecting "):
            total += 1
        if l.startswith("Successfully installed"):
            done = total = max(total, len(l.split()) - 2)
    return done, total

def tv_info():
    for st in sorted(glob.glob("/sys/class/drm/card*-HDMI-A-*/status")):
        if read(st) == "connected":
            d = os.path.dirname(st)
            port = "HDMI %d" % (int(d.rsplit("-", 1)[1]) - 1)
            name = ""
            try:
                with open(os.path.join(d, "edid"), "rb") as f:
                    e = f.read(128)
                for i in (54, 72, 90, 108):
                    if e[i:i + 3] == b"\0\0\0" and e[i + 3] == 0xFC:
                        name = e[i + 5:i + 18].split(b"\n")[0].decode("ascii", "replace").strip()
            except (OSError, IndexError):
                pass
            mode = (read(os.path.join(d, "modes")).splitlines() or [""])[0].replace("x", " × ")
            return (name or "TV") + " · " + port, mode or "Connected"
    return "Not detected", "Check the HDMI cable"

def system_info(env):
    model = read("/proc/device-tree/model").replace("\0", "")
    m = re.search(r"Raspberry Pi (\d+)", model)
    short = ("Pi %s" % m.group(1)) if m else (model or "Raspberry Pi")
    mem = re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo"))
    if mem:
        gb = int(mem.group(1)) / 1048576
        short += " · %d GB" % max(1, round(gb))
    temp = read("/sys/class/thermal/thermal_zone0/temp")
    t = (" · %d °C" % (int(temp) // 1000)) if temp.isdigit() else ""
    return short, "Pi OS Lite, April 2026" + t

def rtc_info(started_rtc, finished_rtc):
    if not finished_rtc:
        return "Checked at step 8", "Keeps time without internet"
    if os.path.exists("/dev/rtc0") or os.path.exists("/dev/rtc"):
        return "Found (DS3231)", "Keeps time without internet"
    return "Not connected", "Time comes from the internet"

# ---------------------------------------------------------------- drawing
def check_icon(d, x, y, r=15):
    d.ellipse([x, y, x + 2 * r, y + 2 * r], fill=GOLD)
    s = r / 15
    d.line([(x + 9 * s, y + 15.5 * s), (x + 13 * s, y + 19.5 * s), (x + 21 * s, y + 10.5 * s)],
           fill=BG, width=max(3, int(3 * s)), joint="curve")

def spin_icon(d, x, y, r=15, phase=0):
    d.ellipse([x + 2, y + 2, x + 2 * r - 2, y + 2 * r - 2], outline=RING, width=4)
    a = (phase * 90) % 360
    d.arc([x + 2, y + 2, x + 2 * r - 2, y + 2 * r - 2], a - 90, a, fill=GOLD, width=4)

def ring_icon(d, x, y, r=15):
    d.ellipse([x + 2, y + 2, x + 2 * r - 2, y + 2 * r - 2], outline=RING, width=3)

def cross_icon(d, x, y, r=15):
    d.ellipse([x, y, x + 2 * r, y + 2 * r], fill=RED)
    s = r / 15
    d.line([(x + 10 * s, y + 10 * s), (x + 20 * s, y + 20 * s)], fill=CREAM, width=3)
    d.line([(x + 20 * s, y + 10 * s), (x + 10 * s, y + 20 * s)], fill=CREAM, width=3)

def warn_icon(d, x, y, col):
    d.polygon([(x + 16, y + 3), (x + 31, y + 29), (x + 1, y + 29)], outline=col, width=3)
    d.line([(x + 16, y + 12), (x + 16, y + 20)], fill=col, width=3)
    d.ellipse([x + 14, y + 23, x + 18, y + 27], fill=col)

def text(d, xy, s, size, weight="Regular", fill=CREAM, anchor="la"):
    d.text(xy, s, font=F(size, weight), fill=fill, anchor=anchor)

def fit(s, size, weight, width):
    f = F(size, weight)
    if f.getlength(s) <= width:
        return s
    while s and f.getlength(s + "…") > width:
        s = s[:-1]
    return s + "…"

def wrap(s, size, weight, width):
    f = F(size, weight); out = []; line = ""
    for w in s.split():
        t = (line + " " + w).strip()
        if f.getlength(t) <= width:
            line = t
        else:
            out.append(line); line = w
    if line:
        out.append(line)
    return out

def header(d, im, env, now, kicker):
    try:
        logo = Image.open(os.path.join(HERE, "logo.png")).convert("RGBA")
        logo.thumbnail((84, 106))
        im.paste(logo, (72, 56 + (106 - logo.height) // 2), logo)
    except OSError:
        pass
    text(d, (184, 64), kicker.upper(), 20, "SemiBold", GOLD)
    text(d, (184, 94), fit(env.get("MOSQUE_NAME", "Salah-e-Waqt display"), 44, "Bold", 1120), 44, "Bold")
    place = env.get("MOSQUE_CITY", "")
    try:
        la, lo = float(env.get("MOSQUE_LAT", "")), float(env.get("MOSQUE_LON", ""))
        place = place or "%.4f° %s, %.4f° %s" % (abs(la), "N" if la >= 0 else "S", abs(lo), "E" if lo >= 0 else "W")
    except ValueError:
        pass
    loc = " · ".join(x for x in (env.get("MOSQUE_CODE", ""), place) if x)
    text(d, (184, 150), loc, 22, "Regular", MUTED)
    text(d, (W - 72, 60), time.strftime("%-I:%M %p", now), 64, "Bold", anchor="ra")
    text(d, (W - 72, 140), time.strftime("%A, %-d %B %Y", now), 22, "Regular", MUTED, anchor="ra")

def footer(d, msg_bold, msg, color=GOLD, ink=BG):
    y = H - 40 - 68
    d.rounded_rectangle([72, y, W - 72, y + 68], 14, fill=color)
    warn_icon(d, 100, y + 18, ink)
    text(d, (150, y + 34), msg_bold, 26, "Bold", ink, anchor="lm")
    x = 150 + F(26, "Bold").getlength(msg_bold) + 18
    text(d, (x, y + 34), msg, 24, "Medium", ink, anchor="lm")

def card(d, x, y, w, h, label, value, sub):
    d.rounded_rectangle([x, y, x + w, y + h], 16, fill=PANEL)
    text(d, (x + 28, y + 22), label.upper(), 18, "SemiBold", DIM)
    text(d, (x + 28, y + 50), fit(value, 28, "SemiBold", w - 56), 28, "SemiBold")
    text(d, (x + 28, y + 88), fit(sub, 20, "Regular", w - 56), 20, "Regular", MUTED)

def fmt_dur(sec):
    sec = int(max(0, sec))
    if sec < 60:
        return "0:%02d" % sec
    if sec < 3600:
        return "%d:%02d" % (sec // 60, sec % 60)
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60)

def mins(sec):
    m = int(round(sec / 60))
    return "under a minute" if m < 1 else ("1 min" if m == 1 else "%d min" % m)

def draw_steps(d, times, now_t, phase, failed=None, x=72, y=232, w=700, h=700):
    d.rounded_rectangle([x, y, x + w, y + h], 20, fill=PANEL)
    text(d, (x + 36, y + 32), "STEPS", 20, "SemiBold", DIM)
    started = dict(times)
    order = [s for s, _ in times]
    current = order[-1] if order else None
    yy = y + 84
    for i, (sid, label, _) in enumerate(STEPS):
        st = "pending"
        if sid in started:
            st = "active" if sid == current else "done"
        if failed and sid == failed:
            st = "failed"
        if st in ("active", "failed"):
            d.rounded_rectangle([x + 22, yy, x + w - 22, yy + 46], 10, fill=REDBG if st == "failed" else ACTIVE)
        ix, iy = x + 36, yy + 8
        if st == "done":
            check_icon(d, ix, iy)
        elif st == "active":
            spin_icon(d, ix, iy, phase=phase)
        elif st == "failed":
            cross_icon(d, ix, iy)
        else:
            ring_icon(d, ix, iy)
        col = DIM if st == "pending" else CREAM
        text(d, (x + 84, yy + 23), fit(label, 24, "Bold" if st in ("active", "failed") else "Medium", w - 230),
             24, "Bold" if st in ("active", "failed") else "Medium", col, anchor="lm")
        if st == "done":
            nxt = order.index(sid) + 1
            end = times[nxt][1] if nxt < len(times) else now_t
            text(d, (x + w - 40, yy + 23), fmt_dur(end - started[sid]), 20, "Regular", DIM, anchor="rm")
        elif st == "active":
            text(d, (x + w - 40, yy + 23), fmt_dur(now_t - started[sid]), 20, "Regular", GOLD, anchor="rm")
        yy += 50

# Feature slides shown while installing, like an OS installer
SLIDES = [
    ("clock",   "Prayer times, always on time",
                "Azan and Jamat for all five prayers and Jumu'ah, with a countdown to the next one."),
    ("phone",   "Update timings from your phone",
                "Change timings in the Salah-e-Waqt app. The display updates in seconds."),
    ("moon",    "Ready for Ramadan and Eid",
                "Sehri, Iftar and Taraweeh in Ramadan, and Eid namaz times when Eid comes."),
    ("sun",     "Sunrise, Zawal and more",
                "Sunrise, Zawal, Ishraq, Chasht and Tahajjud, worked out for your masjid."),
    ("book",    "Hadith and the 99 Names of Allah",
                "Shown on screen through the day."),
    ("tv",      "Switches the TV on and off",
                "The TV turns off at night and back on early in the morning, by itself."),
    ("offline", "Works without internet",
                "The display runs its own WiFi, and the clock module keeps the time."),
]
SLIDE_SECONDS = 8

def slide_icon(d, kind, cx, cy, s=70):
    """Simple gold line icons, drawn (no image files needed)."""
    w = 7
    if kind == "clock":
        d.ellipse([cx - s, cy - s, cx + s, cy + s], outline=GOLD, width=w)
        d.line([(cx, cy), (cx, cy - s * 0.6)], fill=GOLD, width=w)
        d.line([(cx, cy), (cx + s * 0.45, cy + s * 0.2)], fill=GOLD, width=w)
        d.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], fill=GOLD)
    elif kind == "phone":
        d.rounded_rectangle([cx - s * 0.55, cy - s, cx + s * 0.55, cy + s], 18, outline=GOLD, width=w)
        d.line([(cx - 14, cy + s * 0.75), (cx + 14, cy + s * 0.75)], fill=GOLD, width=w)
    elif kind == "moon":
        d.ellipse([cx - s, cy - s, cx + s, cy + s], fill=GOLD)
        o = s * 0.45
        d.ellipse([cx - s + o, cy - s - o * 0.35, cx + s + o, cy + s - o * 0.35], fill=bg_at(cy))
    elif kind == "sun":
        r = s * 0.45
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GOLD, width=w)
        for i in range(8):
            a = i * math.pi / 4
            d.line([(cx + math.cos(a) * s * 0.68, cy + math.sin(a) * s * 0.68),
                    (cx + math.cos(a) * s, cy + math.sin(a) * s)], fill=GOLD, width=w)
    elif kind == "book":
        d.line([(cx, cy - s * 0.7), (cx, cy + s * 0.8)], fill=GOLD, width=w)
        d.polygon([(cx, cy - s * 0.7), (cx - s, cy - s * 0.85), (cx - s, cy + s * 0.65), (cx, cy + s * 0.8)], outline=GOLD, width=w)
        d.polygon([(cx, cy - s * 0.7), (cx + s, cy - s * 0.85), (cx + s, cy + s * 0.65), (cx, cy + s * 0.8)], outline=GOLD, width=w)
    elif kind == "tv":
        d.rounded_rectangle([cx - s, cy - s * 0.7, cx + s, cy + s * 0.5], 12, outline=GOLD, width=w)
        d.line([(cx - s * 0.4, cy + s * 0.85), (cx + s * 0.4, cy + s * 0.85)], fill=GOLD, width=w)
        d.line([(cx, cy + s * 0.5), (cx, cy + s * 0.85)], fill=GOLD, width=w)
    elif kind == "offline":
        for i, r in enumerate((s, s * 0.66, s * 0.33)):
            d.arc([cx - r, cy - r + s * 0.4, cx + r, cy + r + s * 0.4], 225, 315, fill=GOLD, width=w)
        d.ellipse([cx - 10, cy + s * 0.4 - 10, cx + 10, cy + s * 0.4 + 10], fill=GOLD)

def progress_pct(times, lines, now_t):
    """Overall install progress, 0-99, from the steps and apt's own counts."""
    order = [s for s, _ in times]
    current = order[-1] if order else "check"
    total_w = sum(s[2] for s in STEPS); done_w = 0.0
    for sid, _, wt in STEPS:
        if sid == current:
            frac = 0.0
            if sid == "packages":
                n, t = package_progress(lines)
                if t:
                    frac = n / t
            if not frac:
                frac = min(0.9, (now_t - dict(times).get(sid, now_t)) / max(1, wt))
            done_w += wt * frac
            break
        done_w += wt
    return int(min(99, 100 * done_w / total_w))

_bg = None
def background():
    """The app's vertical gradient, made once."""
    global _bg
    if _bg is None:
        col = Image.new("RGB", (1, H))
        for y in range(H):
            t = y / (H - 1)
            col.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
        _bg = col.resize((W, H))
    return _bg.copy()

def bg_at(y):
    t = y / (H - 1)
    return tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM))

def render(mode, env, now_t, phase, times, lines, facts, run):
    im = background()
    d = ImageDraw.Draw(im)
    cx = W // 2
    # logo, top centre
    try:
        logo = Image.open(os.path.join(HERE, "logo.png")).convert("RGBA")
        logo = logo.resize((int(logo.width * 150 / logo.height), 150), Image.LANCZOS)
        im.paste(logo, (cx - logo.width // 2, 90), logo)
    except OSError:
        pass

    if mode in ("installing", "internet"):
        # feature slide
        i = int(now_t // SLIDE_SECONDS) % len(SLIDES)
        kind, title, body = SLIDES[i]
        slide_icon(d, kind, cx, 400)
        text(d, (cx, 530), title, 60, "Bold", anchor="mt")
        yy = 620
        for l in wrap(body, 32, "Regular", 1100):
            text(d, (cx, yy), l, 32, "Regular", SOFT, anchor="mt"); yy += 46
        for k in range(len(SLIDES)):   # dots
            x = cx + (k - (len(SLIDES) - 1) / 2) * 30
            d.ellipse([x - 6, 760 - 6, x + 6, 760 + 6], fill=GOLD if k == i else RING)

    if mode == "installing":
        pct = progress_pct(times, lines, now_t)
        text(d, (cx, 860), "Setting up your display   %d%%" % pct, 34, "SemiBold", anchor="mt")
        bw = 900; by = 920
        d.rounded_rectangle([cx - bw // 2, by, cx + bw // 2, by + 10], 5, fill=RING)
        fw = int(bw * pct / 100)
        if fw > 10:
            d.rounded_rectangle([cx - bw // 2, by, cx - bw // 2 + fw, by + 10], 5, fill=GOLD)
        text(d, (cx, 960), "Don't unplug the power. This takes about 20 minutes.", 26, "Regular", DIM, anchor="mt")

    elif mode == "internet":
        online = os.path.exists(os.path.join(run, "online"))
        ssid = env.get("WIFI_SSID", "salah-e-waqt")
        if online:
            line = "Almost done. Sending the setup email..."
        else:
            line = "Almost done. Turn on the phone hotspot \u201c%s\u201d to send the setup email." % ssid
        text(d, (cx, 860), line, 34, "SemiBold", anchor="mt")
        dl = read(os.path.join(run, "deadline"))
        left = max(0, float(dl) - now_t) if dl else 0
        text(d, (cx, 920), "Open hotspot, no password, with mobile data. Carries on without it in %d:%02d."
             % (left // 60, left % 60), 26, "Regular", DIM, anchor="mt")

    elif mode == "error":
        failed = read(os.path.join(run, "error")) or (times[-1][0] if times else "")
        label = dict((s[0], s[1]) for s in STEPS).get(failed, failed)
        d.ellipse([cx - 70, 380 - 70, cx + 70, 380 + 70], outline=RED, width=8)
        d.line([(cx, 340), (cx, 395)], fill=RED, width=10)
        d.ellipse([cx - 7, 412, cx + 7, 426], fill=RED)
        text(d, (cx, 530), "Setup couldn't finish", 60, "Bold", anchor="mt")
        text(d, (cx, 620), "Unplug the power for 5 seconds and plug it back in to try again.", 32, "Regular", SOFT, anchor="mt")
        text(d, (cx, 920), "If it happens again, send a photo of this screen.   Code: %s" % (failed or "?"),
             26, "Regular", DIM, anchor="mt")

    else:  # finishing
        d.ellipse([cx - 70, 380 - 70, cx + 70, 380 + 70], fill=GOLD)
        d.line([(cx - 32, 383), (cx - 9, 406), (cx + 35, 356)], fill=(28, 28, 30), width=13, joint="curve")
        text(d, (cx, 530), "Your display is ready", 60, "Bold", anchor="mt")
        text(d, (cx, 620), "Restarting...", 32, "Regular", SOFT, anchor="mt")
    return im

# ---------------------------------------------------------------- output
class FB:
    def __init__(self, dev="/dev/fb0"):
        base = "/sys/class/graphics/" + os.path.basename(dev)
        self.w, self.h = (int(x) for x in read(base + "/virtual_size", "1920,1080").split(","))
        self.bpp = int(read(base + "/bits_per_pixel", "32"))
        self.stride = int(read(base + "/stride", "0")) or self.w * self.bpp // 8
        self.f = open(dev, "r+b")

    def show(self, im):
        if im.size != (self.w, self.h):
            im = im.resize((self.w, self.h), Image.BILINEAR)
        if self.bpp == 16:   # RGB565, little-endian (the Pi's usual console format)
            from PIL import ImageChops
            r, g, b = im.convert("RGB").split()
            lo = ImageChops.add(g.point(lambda v: ((v >> 2) & 7) << 5), b.point(lambda v: v >> 3))
            hi = ImageChops.add(r.point(lambda v: (v >> 3) << 3), g.point(lambda v: v >> 5))
            raw = Image.merge("LA", (lo, hi)).tobytes()
        else:
            raw = im.convert("RGBA").tobytes("raw", "BGRA")
        row = self.w * self.bpp // 8
        self.f.seek(0)
        if row == self.stride:
            self.f.write(raw)
        else:
            pad = b"\0" * (self.stride - row)
            self.f.write(b"".join(raw[i * row:(i + 1) * row] + pad for i in range(self.h)))
        self.f.flush()

def facts_for(env, times):
    done = [s for s, _ in times]
    return {
        "tv": tv_info(),
        "rtc": rtc_info("rtc" in done, len(done) > 1 and "rtc" in done[:-1]),
        "system": system_info(env),
        "app": env.get("APP_VERSION", "") or "—",
        "written": ("Written " + env["CARD_WRITTEN"]) if env.get("CARD_WRITTEN") else "",
    }

def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "--demo":
        return demo(sys.argv[2], sys.argv[3])
    for p in ("/sys/class/graphics/fbcon/cursor_blink",):
        try:
            open(p, "w").write("0")
        except OSError:
            pass
    fb = None
    env = load_env(); phase = 0
    while True:
        try:
            if fb is None:
                fb = FB()
            times = stage_times()
            mode = read(os.path.join(RUN, "mode"), "installing")
            if mode == "installing" and not times:
                times = [("check", time.time())]
            lines = log_lines()
            im = render(mode, env, time.time(), phase, times, lines, facts_for(env, times), RUN)
            fb.show(im)
        except Exception as e:  # never die: the screen is only a helper
            sys.stderr.write("screen: %r\n" % (e,)); fb = None
            time.sleep(4)
        phase += 1
        time.sleep(1)

def demo(mode, out):
    import tempfile
    run = tempfile.mkdtemp()
    env = {"MOSQUE_NAME": "Internal Testing Masjid, Jafar Nagar", "MOSQUE_LAT": "21.1702", "MOSQUE_LON": "79.0526",
           "MOSQUE_CODE": "SW-NGP-85-2009", "APP_VERSION": "master · c73dd6a", "CARD_WRITTEN": "23 Dec, 11:35 AM",
           "WIFI_SSID": "salah-e-waqt"}
    t0 = time.mktime((2026, 12, 23, 11, 35, 0, 0, 0, -1))
    seq = [("check", 0), ("packages", 12), ("clone", 303), ("python", 323)]
    lines = ["36 upgraded, 289 newly installed, 0 to remove and 163 not upgraded."] + \
            ["Setting up pkg%d ..." % i for i in range(289)] + \
            ["Processing ./wheels/x.whl"] * 52 + ["Setting up python3-jwt (2.10.1-2) ...",
                                                  "Processing triggers for man-db (2.13.1-1) ..."]
    now = t0 + 7 * 60 + 40
    facts = {"tv": ("SAMSUNG · HDMI 0", "1920 × 1080"), "rtc": ("Checked at step 8", "Keeps time without internet"),
             "system": ("Pi 4 · 4 GB", "Pi OS Lite, April 2026 · 51 °C"), "app": env["APP_VERSION"],
             "written": "Written " + env["CARD_WRITTEN"]}
    if mode == "installing":
        # pretend 31 of 52 python packages are done
        times = [(s, t0 + o) for s, o in seq]
    else:
        seq = [(s, i * 60) for i, s in enumerate(IDS[:10])] + [("internet", 1200)]
        times = [(s, t0 + o) for s, o in seq]
        now = t0 + 1250
    if mode == "internet":
        open(os.path.join(run, "deadline"), "w").write(str(now + 872))
        open(os.path.join(run, "inet-email"), "w").write("waiting")
    if mode == "error":
        times = [(s, t0 + o) for s, o in [("check", 0), ("packages", 12)]]
        open(os.path.join(run, "error"), "w").write("packages")
        lines = ["Unpacking chromium (131.0.6778.204-1~deb13u1) ...",
                 "dpkg: error processing archive /opt/salah-offline/debs/chromium_131.deb (--unpack):",
                 " cannot copy extracted data for './usr/lib/chromium/chromium' to '/usr/lib/chromium/chromium.dpkg-new': failed to write (No space left on device)",
                 "Errors were encountered while processing:", " /opt/salah-offline/debs/chromium_131.deb",
                 "E: Sub-process /usr/bin/dpkg returned an error code (1)", "✗ Package installation failed"]
        now = t0 + 300
    im = render(mode, env, now, 1, times, lines, facts, run)
    im.save(out)
    print("wrote", out)

if __name__ == "__main__":
    main()
