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

BG = (11, 42, 26); PANEL = (17, 54, 34); ACTIVE = (27, 74, 48); RING = (61, 94, 74)
GOLD = (220, 168, 25); CREAM = (248, 244, 232); SOFT = (212, 224, 214)
MUTED = (185, 201, 189); DIM = (143, 168, 151); RED = (229, 72, 77); REDBG = (74, 21, 24)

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

def render(mode, env, now_t, phase, times, lines, facts, run):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    now = time.localtime(now_t)
    order = [s for s, _ in times]
    current = order[-1] if order else "check"

    if mode == "installing":
        header(d, im, env, now, "Display setup")
        draw_steps(d, times, now_t, phase)
        # progress
        total_w = sum(s[2] for s in STEPS)
        done_w = 0.0; sub = ""
        for sid, _, wt in STEPS:
            if sid == current:
                frac = 0.0
                if sid == "packages":
                    n, t = package_progress(lines)
                    if t:
                        frac = n / t; sub = "Installed %d of %d packages from the card" % (n, t)
                elif sid == "python":
                    n, t = pip_progress(lines)
                    if t:
                        sub = "Installing %d packages from the card" % t
                if not frac:
                    el = now_t - dict(times).get(sid, now_t)
                    frac = min(0.9, el / max(1, wt))
                done_w += wt * frac
                break
            done_w += wt
        pct = int(min(99, 100 * done_w / total_w))
        start = times[0][1] if times else now_t
        elapsed = now_t - start
        left = (elapsed / done_w * (total_w - done_w)) if done_w > 30 else (total_w - done_w)
        idx = IDS.index(current) if current in IDS else 0
        x0, y0, w0 = 812, 232, W - 72 - 812
        d.rounded_rectangle([x0, y0, x0 + w0, y0 + 248], 20, fill=PANEL)
        text(d, (x0 + 48, y0 + 34), "Step %d of %d" % (idx + 1, len(STEPS)), 22, "SemiBold", GOLD)
        title = dict((s[0], s[1]) for s in STEPS).get(current, "")
        text(d, (x0 + 48, y0 + 68), fit(title, 52, "Bold", w0 - 380), 52, "Bold")
        text(d, (x0 + w0 - 48, y0 + 26), "%d%%" % pct, 112, "ExtraBold", GOLD, anchor="ra")
        by = y0 + 160
        d.rounded_rectangle([x0 + 48, by, x0 + w0 - 48, by + 22], 11, fill=BG)
        fw = int((w0 - 96) * pct / 100)
        if fw > 22:
            d.rounded_rectangle([x0 + 48, by, x0 + 48 + fw, by + 22], 11, fill=GOLD)
        text(d, (x0 + 48, by + 44), fit(sub or DETAIL.get(current, ""), 24, "Regular", w0 - 560), 24, "Regular", MUTED)
        text(d, (x0 + w0 - 48, by + 44), "%s so far · about %s left" % (mins(elapsed), mins(left)),
             24, "Regular", MUTED, anchor="ra")
        # cards
        cw = (w0 - 40) // 3; ch = 128; cy = y0 + 248 + 32
        cards = [("Internet", "Not needed now", "Installs from the card"),
                 ("TV",) + facts["tv"], ("Clock module",) + facts["rtc"],
                 ("Display app", facts["app"], facts["written"]),
                 ("System",) + facts["system"],
                 ("Display WiFi", "my-hotspot", "Starts when setup is done")]
        for i, c in enumerate(cards):
            card(d, x0 + (i % 3) * (cw + 20), cy + (i // 3) * (ch + 20), cw, ch, *c)
        # latest lines
        ly = cy + 2 * ch + 20 + 32; lh = 932 - ly
        d.rounded_rectangle([x0, ly, x0 + w0, ly + lh], 16, fill=PANEL)
        text(d, (x0 + 28, ly + 22), "LATEST", 18, "SemiBold", DIM)
        recent = [l for l in lines if l.strip() and "##STAGE" not in l][-2:]
        for i, l in enumerate(recent):
            text(d, (x0 + 28, ly + 54 + i * 28), fit(l.strip(), 20, "Regular", w0 - 56), 20, "Regular",
                 SOFT if i == len(recent) - 1 else DIM)
        footer(d, "Do not unplug the power.", "The Pi restarts by itself once at the end. About 20 minutes in total.")

    elif mode == "internet":
        header(d, im, env, now, "Display setup · Step 11 of 12")
        check_icon(d, 72, 232, 28)
        text(d, (148, 260), "Installed. Now connect the internet.", 56, "Bold", anchor="lm")
        x0, y0 = 72, 324; lw = W - 144 - 640 - 40; bh = H - 40 - 68 - 36 - y0
        d.rounded_rectangle([x0, y0, x0 + lw, y0 + bh], 20, fill=PANEL)
        yy = y0 + 40
        for l in wrap("Internet is needed only to send the setup email. Turn on your phone hotspot with these settings:", 28, "Regular", lw - 96):
            text(d, (x0 + 48, yy), l, 28, "Regular", SOFT); yy += 40
        yy += 30; gw = (lw - 96 - 40) // 3
        for i, (k, v) in enumerate([("Hotspot name", env.get("WIFI_SSID", "salah-e-waqt")),
                                    ("Password", "None (open)"), ("Mobile data", "On")]):
            gx = x0 + 48 + i * (gw + 20)
            d.rounded_rectangle([gx, yy, gx + gw, yy + 130], 16, fill=BG)
            text(d, (gx + 28, yy + 26), k.upper(), 20, "SemiBold", DIM)
            text(d, (gx + 28, yy + 62), fit(v, 40, "Bold", gw - 56), 40, "Bold", GOLD)
        yy += 130 + 30
        for l in ("Keep the phone within a few metres of the Pi.",
                  "The Pi finds the hotspot by itself within about a minute."):
            text(d, (x0 + 48, yy), l, 26, "Regular", SOFT); yy += 44
        online = os.path.exists(os.path.join(run, "online"))
        sy = y0 + bh - 40 - 30
        if online:
            check_icon(d, x0 + 48, sy, 14)
            text(d, (x0 + 92, sy + 14), "Connected. Finishing the tasks on the right…", 24, "Regular", MUTED, anchor="lm")
        else:
            spin_icon(d, x0 + 48, sy, 14, phase)
            text(d, (x0 + 92, sy + 14), "Looking for %s…" % env.get("WIFI_SSID", "salah-e-waqt"), 24, "Regular", MUTED, anchor="lm")
        # right column
        rx = x0 + lw + 40; rw = 640
        d.rounded_rectangle([rx, y0, rx + rw, y0 + 250], 20, fill=PANEL)
        text(d, (rx + 36, y0 + 32), "WHEN INTERNET CONNECTS", 20, "SemiBold", DIM)
        names = {"waiting": "Waiting", "running": "Working…", "done": "Done", "failed": "Failed", "skipped": "Skipped"}
        for i, (k, label) in enumerate([("email", "Send setup email"), ("connect", "Sign in to Pi Connect"),
                                        ("clock", "Set the exact time")]):
            st = read(os.path.join(run, "inet-" + k), "waiting")
            iy = y0 + 84 + i * 52
            {"done": check_icon, "failed": cross_icon}.get(st, ring_icon)(d, rx + 36, iy) if st != "running" \
                else spin_icon(d, rx + 36, iy, phase=phase)
            text(d, (rx + 84, iy + 15), label, 26, "SemiBold", anchor="lm")
            text(d, (rx + rw - 36, iy + 15), names.get(st, st), 22, "Regular",
                 GOLD if st == "done" else (RED if st == "failed" else DIM), anchor="rm")
        cy = y0 + 270; chh = bh - 270
        d.rounded_rectangle([rx, cy, rx + rw, cy + chh], 20, fill=PANEL)
        text(d, (rx + 36, cy + 32), "NO INTERNET?", 20, "SemiBold", DIM)
        dl = read(os.path.join(run, "deadline"))
        left = max(0, float(dl) - now_t) if dl else 0
        text(d, (rx + 36, cy + 70), "%d:%02d" % (left // 60, left % 60), 72, "ExtraBold", GOLD)
        yy = cy + 170
        for l in wrap("Setup finishes anyway when this reaches zero. The email is sent later, the next time the display finds the %s hotspot."
                      % env.get("WIFI_SSID", "salah-e-waqt"), 24, "Regular", rw - 72):
            text(d, (rx + 36, yy), l, 24, "Regular", SOFT); yy += 34
        footer(d, "Do not unplug the power.", "After this, the Pi restarts once and shows the TV checklist.")

    elif mode == "error":
        failed = read(os.path.join(run, "error")) or current
        header(d, im, env, now, "Display setup · stopped")
        draw_steps(d, times, now_t, phase, failed=failed)
        x0, y0, w0 = 812, 232, W - 72 - 812
        d.rounded_rectangle([x0, y0, x0 + w0, y0 + 200], 20, fill=REDBG)
        label = dict((s[0], s[1]) for s in STEPS).get(failed, failed)
        text(d, (x0 + 48, y0 + 34), "SETUP STOPPED AT STEP %d" % (IDS.index(failed) + 1 if failed in IDS else 0), 22, "SemiBold", RED)
        text(d, (x0 + 48, y0 + 70), fit(label, 52, "Bold", w0 - 96), 52, "Bold")
        text(d, (x0 + 48, y0 + 146), "Send a photo of this screen. Setup tries again when the Pi restarts.", 26, "Regular", SOFT)
        ly = y0 + 232; lh = 932 - ly
        d.rounded_rectangle([x0, ly, x0 + w0, ly + lh], 16, fill=PANEL)
        text(d, (x0 + 28, ly + 22), "LAST LINES OF THE LOG  (/var/log/salah-setup.log)", 18, "SemiBold", DIM)
        recent = [l for l in lines if l.strip() and "##STAGE" not in l][-16:]
        for i, l in enumerate(recent):
            text(d, (x0 + 28, ly + 56 + i * 27), fit(l.strip(), 19, "Regular", w0 - 56), 19, "Regular", SOFT)
        footer(d, "To try again:", "unplug the power for 5 seconds and plug it back in.", RED, CREAM)

    else:  # finishing
        header(d, im, env, now, "Display setup · done")
        cx, cy = W // 2, 430
        d.ellipse([cx - 90, cy - 90, cx + 90, cy + 90], fill=GOLD)
        d.line([(cx - 42, cy + 4), (cx - 12, cy + 34), (cx + 46, cy - 32)], fill=BG, width=16, joint="curve")
        text(d, (cx, cy + 150), "Setup complete", 72, "Bold", anchor="mt")
        text(d, (cx, cy + 250), "Restarting. Next the TV shows the checklist of TV settings.", 30, "Regular", SOFT, anchor="mt")
        total = (now_t - times[0][1]) if times else 0
        text(d, (cx, cy + 310), "Took %s" % mins(total), 26, "Regular", DIM, anchor="mt")
        footer(d, "Do not unplug the power.", "The Pi is restarting.")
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
