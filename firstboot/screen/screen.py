#!/usr/bin/env python3
"""Salah-e-Waqt first-boot setup screen (animated).

Draws straight onto the TV (Linux framebuffer /dev/fb0), so it works before any
desktop or browser is installed. Needs only Python 3 and Pillow (python3-pil,
installed from the card first). Looks like an OS installer: the logo, one
display feature at a time, and a single status line with a progress bar.

It reads what the setup runner writes to /run/salah-setup/:
  mode       installing | internet | error | finishing
  stages     one line per step started: "<step-id> <unix-time>"
  online     exists while the Pi has internet
  wifi       "joined": on the hotspot but no internet yet
  error      the step that failed (shown as a small code)
and /var/log/salah-setup.log for apt's package counts.

  screen.py                         run on the Pi (about 12 frames a second)
  screen.py --demo MODE OUT.png     one sample frame
  screen.py --video MODE DIR SECS   numbered sample frames, for a preview video
"""
import os, re, sys, time, math, shlex

from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = "/run/salah-setup"
LOG = "/var/log/salah-setup.log"
ENV = os.environ.get("SALAH_ENV", "/run/salah-setup/screen.env")
W, H = 1920, 1080
FPS = 12

# Salah-e-Waqt app theme (lib/theme/app_colors.dart): slate gradient, gold accent, white text
BG_TOP = (42, 45, 62); BG_BOTTOM = (33, 35, 48)          # #2A2D3E -> #212330
def _mix(alpha, base=(38, 40, 55)):                       # white at alpha over the background
    return tuple(int(c + (255 - c) * alpha) for c in base)
GOLD = (212, 175, 55)                                     # #D4AF37
GOLD_LIGHT = (240, 214, 130)
WHITE = (255, 255, 255); SOFT = _mix(0.80); DIM = _mix(0.55); RING = _mix(0.20)
RED = (229, 72, 77); INK = (28, 28, 30)

# install steps and rough seconds on a Pi 4 (only for the percentage)
STEPS = [("check", 15), ("packages", 600), ("clone", 20), ("python", 60), ("mosque", 5),
         ("network", 30), ("security", 20), ("rtc", 20), ("kiosk", 40), ("display", 15),
         ("internet", 0), ("restart", 0)]

# kind: an icon name, "pic:<file>[,<file>]" (pictures in img/), or "qr"
SLIDES = [
    ("mosque",  "Salah times, always on time",
                "Azan and Jamat for all five prayers and Jumu'ah, with a countdown to the next Salah."),
    ("pic:display-1", "Big and clear for the whole masjid",
                "The live clock, every Salah time and the next Jamat, easy to read from the back row."),
    ("pic:phone-05", "Update timings from your phone",
                "Change timings in the Salah-e-Waqt app. The display updates in seconds."),
    ("pic:display-3", "Ready for Ramadan and Eid",
                "Sehri, Iftar and Taraweeh in Ramadan, and Eid namaz times when Eid comes."),
    ("hijri",   "Hijri date",
                "The Islamic date is shown in turn with the English date, and changes at Maghrib."),
    ("sun",     "Sunrise, Zawal and more",
                "Sunrise, Zawal, Ishraq, Chasht and Tahajjud, worked out for your masjid."),
    ("pic:display-4", "Hadith and the 99 Names of Allah",
                "Shown on screen through the day."),
    ("pic:display-1,display-2", "Choose the look",
                "Light or dark. Pick the display's theme from the Salah-e-Waqt app."),
    ("display", "Switches the display on and off",
                "The display turns off at night and back on early in the morning, by itself."),
    ("offline", "Works without internet",
                "The display runs its own WiFi, and the clock module keeps the time."),
    ("steps",   "What happens next",
                "Turn on the phone hotspot \u201csalah-e-waqt\u201d when the screen asks|"
                "Open the Salah-e-Waqt app and save your masjid's timings|"
                "The display goes live with your timings"),
    ("qr",      "Get the Salah-e-Waqt app",
                "Scan the code with your phone camera. Free on Android and iPhone."),
    ("pic:phone-01", "Your masjid's times on your phone",
                "Exact Azan and Jamat times from your own masjid, wherever you are."),
    ("pic:phone-02", "Find a masjid near you",
                "Search by name, or see the masjids closest to you."),
    ("pic:phone-03", "Azan on time, every Salah",
                "Your phone gives the Azan at your masjid's time, and shows when the Jamat is."),
    ("pic:phone-04", "Directions to the masjid",
                "Open the way to any masjid in Google Maps with one tap."),
]
# Urdu for each slide above (same order): title, text. For "steps", the text
# holds the steps split by "|". Drawn ahead of time into img/ur/ by
# tools/urdu/render_urdu.py (the Pi may not be able to shape Urdu itself):
# run it again after changing these lines.
URDU = [
    ("نماز کے اوقات، ہمیشہ وقت پر",
     "پانچوں نمازوں اور جمعہ کی اذان اور جماعت، اگلی نماز تک باقی وقت کے ساتھ۔"),
    ("پوری مسجد کے لیے بڑا اور صاف",
     "چلتی گھڑی، ہر نماز کا وقت اور اگلی جماعت، آخری صف سے بھی آسانی سے پڑھیں۔"),
    ("اپنے فون سے اوقات بدلیں",
     "صلاۃ الوقت ایپ میں اوقات بدلیں۔ ڈسپلے چند سیکنڈ میں بدل جاتا ہے۔"),
    ("رمضان اور عید کے لیے تیار",
     "رمضان میں سحری، افطار اور تراویح، اور عید پر عید کی نماز کا وقت۔"),
    ("ہجری تاریخ",
     "اسلامی تاریخ انگریزی تاریخ کے ساتھ باری باری دکھائی جاتی ہے، اور مغرب پر بدلتی ہے۔"),
    ("طلوعِ آفتاب، زوال اور مزید",
     "طلوعِ آفتاب، زوال، اشراق، چاشت اور تہجد، آپ کی مسجد کے مقام کے مطابق۔"),
    ("حدیث اور اللہ کے ۹۹ نام",
     "دن بھر اسکرین پر دکھائے جاتے ہیں۔"),
    ("اپنی پسند کا انداز چنیں",
     "لائٹ یا ڈارک۔ ڈسپلے کی تھیم صلاۃ الوقت ایپ سے چنیں۔"),
    ("ڈسپلے خود بند اور چالو ہوتا ہے",
     "ڈسپلے رات کو بند ہو جاتا ہے اور صبح سویرے خود دوبارہ چالو ہو جاتا ہے۔"),
    ("انٹرنیٹ کے بغیر چلتا ہے",
     "ڈسپلے کا اپنا وائی فائی ہے، اور گھڑی کا ماڈیول وقت درست رکھتا ہے۔"),
    ("آگے کیا ہوگا",
     "جب اسکرین کہے تو فون کا ہاٹ اسپاٹ salah-e-waqt آن کریں|"
     "صلاۃ الوقت ایپ کھولیں اور اپنی مسجد کے اوقات محفوظ کریں|"
     "ڈسپلے آپ کے اوقات کے ساتھ چالو ہو جاتا ہے"),
    ("صلاۃ الوقت ایپ حاصل کریں",
     "فون کے کیمرے سے کوڈ اسکین کریں۔ اینڈرائیڈ اور آئی فون پر مفت۔"),
    ("آپ کی مسجد کے اوقات آپ کے فون پر",
     "اپنی مسجد کی اذان اور جماعت کے صحیح اوقات، آپ جہاں بھی ہوں۔"),
    ("اپنے قریب مسجد تلاش کریں",
     "نام سے تلاش کریں، یا اپنے سب سے قریب کی مساجد دیکھیں۔"),
    ("ہر نماز پر وقت پر اذان",
     "آپ کا فون آپ کی مسجد کے وقت پر اذان دیتا ہے، اور جماعت کا وقت دکھاتا ہے۔"),
    ("مسجد تک راستہ",
     "ایک ٹیپ میں کسی بھی مسجد کا راستہ گوگل میپس میں کھولیں۔"),
]
assert len(URDU) == len(SLIDES)

SLIDE_SECONDS = 7          # each language; a feature shows 14 s in all
FADE = 0.7

ICON_Y = 400          # centre of the icon
TEXT_Y = 520          # top of the slide's title

# ---------------------------------------------------------------- small helpers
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

def ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3

def back_out(x):          # overshoots a little, then settles
    x = max(0.0, min(1.0, x)); c = 1.70158
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2

def with_alpha(layer, a):
    """Same RGBA layer at a fraction of its opacity."""
    if a >= 0.999:
        return layer
    out = layer.copy()
    out.putalpha(layer.getchannel("A").point(lambda v: int(v * a)))
    return out

# ---------------------------------------------------------------- what's happening
def stage_times():
    out = []
    ids = [s for s, _ in STEPS]
    for line in read(os.path.join(RUN, "stages")).splitlines():
        p = line.split()
        if len(p) == 2 and p[0] in ids:
            out.append((p[0], float(p[1])))
    return out

def package_progress():
    """(done, total) for the apt step, from apt's own output in the log."""
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 600000))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return 0, 0
    total = done = 0
    for l in data.splitlines():
        m = re.search(r"(\d+) upgraded, (\d+) newly installed", l)
        if m:
            total = int(m.group(1)) + int(m.group(2)); done = 0
        elif l.startswith("Setting up "):
            done += 1
    return done, total

def progress_pct(times, now_t, pkg):
    order = [s for s, _ in times]
    current = order[-1] if order else "check"
    total_w = sum(w for _, w in STEPS); done_w = 0.0
    for sid, wt in STEPS:
        if sid == current:
            frac = 0.0
            if sid == "packages" and pkg[1]:
                frac = pkg[0] / pkg[1]
            if not frac:
                frac = min(0.9, (now_t - dict(times).get(sid, now_t)) / max(1, wt))
            done_w += wt * frac
            break
        done_w += wt
    return min(99.0, 100 * done_w / total_w)

def time_left(times, now_t, pct):
    """Seconds left, from how fast setup has really gone so far (None = too early to say)."""
    if not times or pct < 5:
        return None
    elapsed = now_t - times[0][1]
    if elapsed < 60:
        return None
    left = elapsed * (100 - pct) / pct
    return max(30, min(left, 40 * 60))

# ---------------------------------------------------------------- icons (animated)
def draw_icon(kind, t, s=70):
    """A gold line icon on a transparent square, moving with time t (seconds)."""
    S = 2 * s + 60
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = cy = S // 2; w = 7
    if kind == "clock":
        d.ellipse([cx - s, cy - s, cx + s, cy + s], outline=GOLD, width=w)
        for k in range(12):
            a = k * math.pi / 6
            r1 = s * (0.72 if k % 3 == 0 else 0.8)
            d.line([(cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                    (cx + math.cos(a) * s * 0.88, cy + math.sin(a) * s * 0.88)], fill=GOLD, width=4)
        am = t * 2 * math.pi / 4 - math.pi / 2          # minute hand: one turn in 4 s
        ah = t * 2 * math.pi / 48 - math.pi / 2         # hour hand: 12 times slower
        d.line([(cx, cy), (cx + math.cos(ah) * s * 0.42, cy + math.sin(ah) * s * 0.42)], fill=GOLD, width=w + 1)
        d.line([(cx, cy), (cx + math.cos(am) * s * 0.62, cy + math.sin(am) * s * 0.62)], fill=GOLD, width=w - 2)
        d.ellipse([cx - 9, cy - 9, cx + 9, cy + 9], fill=GOLD)
    elif kind == "phone":
        px = cx - 18
        d.rounded_rectangle([px - s * 0.5, cy - s * 0.95, px + s * 0.5, cy + s * 0.95], 16, outline=GOLD, width=w)
        d.line([(px - 12, cy + s * 0.72), (px + 12, cy + s * 0.72)], fill=GOLD, width=w)
        for k in range(3):                               # waves going out to the display
            ph = (t * 0.8 - k * 0.33) % 1.0
            alpha = int(255 * (1 - ph))
            r = s * (0.45 + 0.75 * ph)
            d.arc([px + s * 0.25 - r, cy - s * 0.35 - r, px + s * 0.25 + r, cy - s * 0.35 + r],
                  -60, 0, fill=GOLD + (alpha,), width=6)
    elif kind == "moon":
        d.ellipse([cx - s, cy - s, cx + s, cy + s], fill=GOLD)
        o = s * 0.45
        d.ellipse([cx - s + o, cy - s - o * 0.35, cx + s + o, cy + s - o * 0.35], fill=(0, 0, 0, 0))
        for k, (sx, sy, sz) in enumerate([(0.72, -0.55, 16), (1.05, 0.1, 10), (0.55, 0.55, 8)]):
            tw = 0.55 + 0.45 * math.sin(t * 3 + k * 2.1)  # twinkling stars
            r = sz * tw; x = cx + s * sx; y = cy + s * sy
            d.polygon([(x, y - r), (x + r * 0.28, y - r * 0.28), (x + r, y), (x + r * 0.28, y + r * 0.28),
                       (x, y + r), (x - r * 0.28, y + r * 0.28), (x - r, y), (x - r * 0.28, y - r * 0.28)],
                      fill=GOLD_LIGHT + (int(255 * tw),))
    elif kind == "sun":
        r = s * 0.42
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GOLD, width=w)
        rot = t * 0.6
        for k in range(8):
            a = k * math.pi / 4 + rot
            L = s * (0.95 + 0.08 * math.sin(t * 3 + k))
            d.line([(cx + math.cos(a) * s * 0.62, cy + math.sin(a) * s * 0.62),
                    (cx + math.cos(a) * L, cy + math.sin(a) * L)], fill=GOLD, width=w)
    elif kind == "book":
        by = cy + 6 * math.sin(t * 2)                    # gently floats
        d.line([(cx, by - s * 0.7), (cx, by + s * 0.8)], fill=GOLD, width=w)
        d.polygon([(cx, by - s * 0.7), (cx - s, by - s * 0.85), (cx - s, by + s * 0.65), (cx, by + s * 0.8)],
                  outline=GOLD, width=w)
        d.polygon([(cx, by - s * 0.7), (cx + s, by - s * 0.85), (cx + s, by + s * 0.65), (cx, by + s * 0.8)],
                  outline=GOLD, width=w)
        for k in range(3):
            yy = by - s * 0.35 + k * s * 0.32
            d.line([(cx - s * 0.75, yy - 4), (cx - s * 0.2, yy)], fill=GOLD, width=4)
            d.line([(cx + s * 0.2, yy), (cx + s * 0.75, yy - 4)], fill=GOLD, width=4)
    elif kind == "mosque":
        base = cy + s * 0.85
        cx -= s * 0.12                                   # make room on the right for the Azan waves
        dx = -s * 0.25                                   # building left of centre, minaret right
        d.line([(cx - s * 0.8 + dx, base), (cx + s * 1.0, base)], fill=GOLD, width=w)
        d.rectangle([cx - s * 0.7 + dx, cy - s * 0.05, cx + s * 0.7 + dx, base], outline=GOLD, width=w)
        d.chord([cx - s * 0.62 + dx, cy - s * 0.75, cx + s * 0.62 + dx, cy + s * 0.5], 180, 360, outline=GOLD, width=w)
        d.line([(cx + dx, cy - s * 0.75 + 2), (cx + dx, cy - s * 0.98)], fill=GOLD, width=5)
        d.ellipse([cx + dx - 6, cy - s * 1.08 - 6, cx + dx + 6, cy - s * 1.08 + 6], fill=GOLD)
        d.chord([cx - s * 0.22 + dx, cy + s * 0.35, cx + s * 0.22 + dx, cy + s * 0.75], 180, 360, fill=GOLD)
        d.rectangle([cx - s * 0.22 + dx, cy + s * 0.55, cx + s * 0.22 + dx, base], fill=GOLD)
        mx = cx + s * 0.82
        d.rectangle([mx - s * 0.13, cy - s * 0.55, mx + s * 0.13, base], outline=GOLD, width=w - 2)
        d.polygon([(mx - s * 0.17, cy - s * 0.55), (mx + s * 0.17, cy - s * 0.55), (mx, cy - s * 0.95)], fill=GOLD)
        for k in range(3):                               # the Azan going out from the minaret
            ph = (t * 0.6 - k * 0.33) % 1.0
            r = s * (0.25 + 0.45 * ph)
            d.arc([mx - r, cy - s * 0.75 - r, mx + r, cy - s * 0.75 + r], -40, 40,
                  fill=GOLD + (int(230 * (1 - ph)),), width=5)
    elif kind == "hijri":
        d.rounded_rectangle([cx - s * 0.85, cy - s * 0.7, cx + s * 0.85, cy + s * 0.9], 14, outline=GOLD, width=w)
        d.line([(cx - s * 0.85, cy - s * 0.3), (cx + s * 0.85, cy - s * 0.3)], fill=GOLD, width=w)
        for x in (-0.45, 0.45):
            d.line([(cx + s * x, cy - s * 0.95), (cx + s * x, cy - s * 0.55)], fill=GOLD, width=w)
        ph = (math.sin(t * 1.2) + 1) / 2                 # the crescent waxes and wanes
        r = s * 0.36; mcx, mcy = cx, cy + s * 0.32
        moon = Image.new("L", (S, S), 0); md = ImageDraw.Draw(moon)
        md.ellipse([mcx - r, mcy - r, mcx + r, mcy + r], fill=255)
        o = r * (0.2 + 1.3 * ph)
        md.ellipse([mcx - r + o, mcy - r - 3, mcx + r + o, mcy + r - 3], fill=0)
        im.paste(Image.new("RGBA", (S, S), GOLD + (255,)), (0, 0), moon)
    elif kind == "theme":
        cols = [GOLD, (62, 110, 84), (120, 132, 170)]
        sel = (t / 1.6) % 3                              # the selection moves between swatches
        for k, c in enumerate(cols):
            x = cx + (k - 1) * s * 0.66
            d.ellipse([x - s * 0.24, cy - s * 0.24, x + s * 0.24, cy + s * 0.24], fill=c)
        cur = int(sel) % 3; nxt = (cur + 1) % 3
        fr = ease_out(((sel % 1) - 0.65) / 0.35)        # glide to the next one near the end
        x = cx + ((cur - 1) + ((nxt - 1) - (cur - 1)) * fr) * s * 0.66
        d.ellipse([x - s * 0.34, cy - s * 0.34, x + s * 0.34, cy + s * 0.34], outline=WHITE, width=5)
        d.rounded_rectangle([cx - s * 1.15, cy - s * 0.75, cx + s * 1.15, cy + s * 0.75], 22, outline=GOLD, width=w)
    elif kind == "display":
        on = 0.5 + 0.5 * math.sin(t * math.pi / 2)     # screen fades on and off
        d.rounded_rectangle([cx - s * 0.9, cy - s * 0.62, cx + s * 0.9, cy + s * 0.48], 10,
                            fill=GOLD + (int(150 * on),))
        d.rounded_rectangle([cx - s, cy - s * 0.7, cx + s, cy + s * 0.55], 12, outline=GOLD, width=w)
        d.line([(cx - s * 0.4, cy + s * 0.9), (cx + s * 0.4, cy + s * 0.9)], fill=GOLD, width=w)
        d.line([(cx, cy + s * 0.55), (cx, cy + s * 0.9)], fill=GOLD, width=w)
    elif kind == "offline":
        step = int(t * 2) % 5                            # dot, then each wave lights up
        oy = cy + s * 0.45
        d.ellipse([cx - 11, oy - 11, cx + 11, oy + 11], fill=GOLD)
        for k, r in enumerate((s * 0.4, s * 0.72, s * 1.04)):
            lit = step > k
            d.arc([cx - r, oy - r, cx + r, oy + r], 225, 315, fill=GOLD if lit else RING + (255,), width=w)
    return im

def check_icon(t, s=70):
    """Gold circle that pops in, then its tick draws itself."""
    S = 2 * s + 40
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    c = S // 2; r = s * back_out(t / 0.5)
    if r > 1:
        d.ellipse([c - r, c - r, c + r, c + r], fill=GOLD)
    p = ease_out((t - 0.35) / 0.4)
    if p > 0:
        pts = [(c - 32, c + 3), (c - 9, c + 26), (c + 35, c - 24)]
        l1 = math.dist(pts[0], pts[1]); l2 = math.dist(pts[1], pts[2]); L = (l1 + l2) * p
        if L <= l1:
            q = L / l1; end = (pts[0][0] + (pts[1][0] - pts[0][0]) * q, pts[0][1] + (pts[1][1] - pts[0][1]) * q)
            d.line([pts[0], end], fill=INK, width=13, joint="curve")
        else:
            q = (L - l1) / l2; end = (pts[1][0] + (pts[2][0] - pts[1][0]) * q, pts[1][1] + (pts[2][1] - pts[1][1]) * q)
            d.line([pts[0], pts[1], end], fill=INK, width=13, joint="curve")
    return im

# ---------------------------------------------------------------- pictures
_imgs = {}
def picture(name, width=None, height=None, radius=18):
    """A picture from img/ with rounded corners and a soft shadow, as RGBA."""
    k = (name, width, height)
    if k in _imgs:
        return _imgs[k]
    try:
        im = Image.open(os.path.join(HERE, "img", name + (".png" if name == "qr" else ".jpg"))).convert("RGB")
    except OSError:
        _imgs[k] = None; return None
    if width:
        im = im.resize((width, int(im.height * width / im.width)), Image.LANCZOS)
    elif height:
        im = im.resize((int(im.width * height / im.height), height), Image.LANCZOS)
    pad = 30
    out = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (0, 0, 0, 0))
    sh = Image.new("L", out.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle([pad, pad + 10, pad + im.width, pad + im.height + 10], radius, fill=110)
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    out.paste((0, 0, 0, 255), (0, 0), sh)
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius, fill=255)
    out.paste(im, (pad, pad), mask)
    _imgs[k] = out
    return out

def qr_tile(size):
    """The app QR code on a white rounded card."""
    q = picture("qr", width=size, radius=14)
    return q

# ---------------------------------------------------------------- the scene
class Scene:
    def __init__(self, env):
        self.env = env
        self.shown_pct = 0.0
        self.mode = None; self.mode_since = 0.0
        self._slides = {}
        self.base = self._base()

    def _base(self):
        col = Image.new("RGB", (1, H))
        for y in range(H):
            t = y / (H - 1)
            col.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
        im = col.resize((W, H))
        try:
            logo = Image.open(os.path.join(HERE, "logo.png")).convert("RGBA")
            logo = logo.resize((int(logo.width * 120 / logo.height), 120), Image.LANCZOS)
            im.paste(logo, (W // 2 - logo.width // 2, 48), logo)
        except OSError:
            pass
        name = self.env.get("MOSQUE_NAME", "").strip()
        d = ImageDraw.Draw(im)
        hi = "Assalamu Alaikum"
        if name:
            f1, f2 = F(30, "SemiBold"), F(30, "Regular")
            rest = ",  " + name
            while f1.getlength(hi) + f2.getlength(rest) > 1500 and len(rest) > 10:
                rest = rest[:-2].rstrip(" ,") + "\u2026"
            x = W // 2 - (f1.getlength(hi) + f2.getlength(rest)) / 2
            d.text((x, 186), hi, font=f1, fill=GOLD)
            d.text((x + f1.getlength(hi), 186), rest, font=f2, fill=SOFT)
        return im

    def slide_text(self, i, lang="en"):
        """Title and description of slide i on a transparent layer (made once)."""
        if (i, lang) in self._slides:
            return self._slides[(i, lang)]
        kind, title, body = SLIDES[i]
        pic = kind.startswith("pic:") or kind == "qr"
        if lang == "ur":
            lay = self.urdu_text(i, kind, pic)
        elif kind == "steps":                                 # a title and numbered steps
            lay = Image.new("RGBA", (1400, 420), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
            d.text((700, 0), title, font=F(60, "Bold"), fill=WHITE, anchor="mt")
            steps = body.split("|")
            f = F(36, "Medium")
            tw = max(f.getlength(x) for x in steps) + 90
            x0 = 700 - tw / 2
            for n, line in enumerate(steps):
                y = 130 + n * 95
                d.ellipse([x0, y, x0 + 60, y + 60], fill=GOLD)
                d.text((x0 + 30, y + 31), str(n + 1), font=F(34, "Bold"), fill=INK, anchor="mm")
                d.text((x0 + 90, y + 30), line, font=f, fill=WHITE, anchor="lm")
            lay = lay.crop((0, 0, 1400, 130 + len(steps) * 95))
        elif pic:                                             # text on the right, left-aligned
            lay = Image.new("RGBA", (760, 420), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
            y = 0
            for l in wrap(title, 56, "Bold", 740):
                d.text((0, y), l, font=F(56, "Bold"), fill=WHITE); y += 70
            y += 18
            for l in wrap(body, 32, "Regular", 700):
                d.text((0, y), l, font=F(32, "Regular"), fill=SOFT); y += 46
            if kind == "qr":
                d.text((0, y + 20), "salah-e-waqt-mobile.web.app/get", font=F(28, "Medium"), fill=GOLD)
                y += 60
            lay = lay.crop((0, 0, 760, y + 10))
        else:
            lay = Image.new("RGBA", (1400, 200), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
            d.text((700, 0), title, font=F(60, "Bold"), fill=WHITE, anchor="mt")
            y = 92
            for l in wrap(body, 32, "Regular", 1100):
                d.text((700, y), l, font=F(32, "Regular"), fill=SOFT, anchor="mt"); y += 46
        self._slides[(i, lang)] = lay
        return lay

    def urdu_text(self, i, kind, pic):
        """The Urdu slide's words, from the pictures drawn by tools/urdu/render_urdu.py (right to left)."""
        t, b = self.urdu(i, "t"), self.urdu(i, "b")
        if kind == "steps":
            lay = Image.new("RGBA", (1400, 700), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
            y = 0
            if t:
                lay.paste(t, (700 - t.width // 2, y), t); y += t.height + 24
            rows = [self.urdu(i, str(n)) for n in (1, 2, 3)]
            rows = [r for r in rows if r]
            tw = max([r.width for r in rows] or [600]) + 90
            xr = 700 + tw // 2                                 # numbers on the right, text to their left
            for n, r in enumerate(rows):
                h = max(70, r.height)
                cy = y + h // 2
                d.ellipse([xr - 60, cy - 30, xr, cy + 30], fill=GOLD)
                d.text((xr - 30, cy + 1), str(n + 1), font=F(34, "Bold"), fill=INK, anchor="mm")
                lay.paste(r, (xr - 90 - r.width, cy - r.height // 2), r)
                y += h + 24
            return lay.crop((0, 0, 1400, y))
        if pic:                                               # text on the right, right-aligned
            parts = [p for p in (t, b) if p]
            en = self.slide_text(i, "en")
            w = max([560, (en.getbbox() or (0, 0, 560))[2]] + [p.width for p in parts])
            h = sum(p.height for p in parts) + 18 * (len(parts) - 1) + (70 if kind == "qr" else 0)
            lay = Image.new("RGBA", (w, max(h, 1)), (0, 0, 0, 0)); y = 0
            for p in parts:
                lay.paste(p, (w - p.width, y), p); y += p.height + 18
            if kind == "qr":
                d = ImageDraw.Draw(lay)
                d.text((w, y + 10), "salah-e-waqt-mobile.web.app/get", font=F(28, "Medium"), fill=GOLD, anchor="ra")
            return lay
        parts = [p for p in (t, b) if p]
        h = sum(p.height for p in parts) + 14 * (len(parts) - 1)
        lay = Image.new("RGBA", (1400, max(h, 1)), (0, 0, 0, 0)); y = 0
        for p in parts:
            lay.paste(p, (700 - p.width // 2, y), p); y += p.height + 14
        return lay

    def urdu(self, i, part):
        """Pre-drawn Urdu line(s) for slide i: part "t" (title), "b" (text) or "1".."3" (a step)."""
        k = ("ur", i, part)
        if k not in self._slides:
            try:
                self._slides[k] = Image.open(os.path.join(HERE, "img", "ur", "s%02d-%s.png" % (i, part))).convert("RGBA")
            except OSError:
                self._slides[k] = None
        return self._slides[k]

    def slide_picture(self, i):
        """The picture side of a picture slide (made once), centred in a 900 x 560 box."""
        k = ("pic", i)
        if k in self._slides:
            return self._slides[k]
        kind = SLIDES[i][0]
        box = Image.new("RGBA", (900, 560), (0, 0, 0, 0))
        if kind == "qr":
            ph = picture("phone-01", height=500)
            q = qr_tile(260)
            if ph:
                box.alpha_composite(ph, (230, 280 - ph.height // 2))
            if q:
                box.alpha_composite(q, (470, 560 - q.height))
        else:
            names = kind[4:].split(",")
            if len(names) == 1:
                n = names[0]
                im = picture(n, height=500) if n.startswith("phone") else picture(n, width=760)
                if im:
                    box.alpha_composite(im, (450 - im.width // 2, 280 - im.height // 2))
            else:                                        # two pictures, overlapping
                a = picture(names[0], width=560); b = picture(names[1], width=560)
                if a: box.alpha_composite(a, (0, 20))
                if b: box.alpha_composite(b, (900 - b.width, 560 - b.height - 10))
        box = box.crop(box.getbbox())                    # just the pictures, so the slide can be centred
        self._slides[k] = box
        return box

    def slides(self, im, d, t):
        # every feature twice: first in English, then the same slide in Urdu
        n = len(SLIDES); j = int(t // SLIDE_SECONDS) % (2 * n); local = t % SLIDE_SECONDS
        i, lang = j // 2, ("ur" if j % 2 else "en")
        a_in = ease_out(local / FADE); a_out = ease_out((SLIDE_SECONDS - local) / FADE)
        if lang == "ur":
            a_in = 1.0                        # the picture stays; only the words change
        if lang == "en":
            a_out = 1.0
        a = min(a_in, a_out); dy = int((1 - a_in) * 40 - (1 - a_out) * 30)
        # the words cross-fade between the two languages
        wa = min(ease_out(local / FADE), ease_out((SLIDE_SECONDS - local) / FADE))
        kind = SLIDES[i][0]
        lay = with_alpha(self.slide_text(i, lang), min(a, wa))
        if kind.startswith("pic:") or kind == "qr":
            dx = int((1 - a_in) * 60)
            pic = with_alpha(self.slide_picture(i), a)
            ph = (local + (SLIDE_SECONDS if lang == "ur" else 0)) / (2 * SLIDE_SECONDS)
            drift = int(math.sin(ph * math.pi) * 8)          # one slow drift over both languages
            # same place for both languages, so the picture doesn't jump
            tw = max(560, max((self.slide_text(i, l).getbbox() or (0, 0, 560))[2] for l in ("en", "ur")))
            x0 = (W - (pic.width + 50 + tw)) // 2          # picture and text centred together
            im.paste(pic, (x0 - dx, 510 - pic.height // 2 + drift), pic)
            im.paste(lay, (x0 + pic.width + 50 + dx, 510 - lay.height // 2 + dy), lay)
        elif kind == "steps":
            im.paste(lay, (W // 2 - 700, max(240, 500 - lay.height // 2) + dy), lay)
        else:
            icon = with_alpha(draw_icon(kind, t), a)
            im.paste(icon, (W // 2 - icon.width // 2, ICON_Y - icon.height // 2 + dy), icon)
            im.paste(lay, (W // 2 - 700, TEXT_Y + dy), lay)
        # dots: one per feature; the current one stretches into a pill over both languages
        gap = 26; x0 = W // 2 - (n - 1) * gap / 2 - 8
        prog = (local + (SLIDE_SECONDS if lang == "ur" else 0)) / (2 * SLIDE_SECONDS)
        for k in range(n):
            x = x0 + k * gap + (14 if k > i else 0)
            if k == i:
                w = 12 + 14 * ease_out(prog / 0.2)
                d.rounded_rectangle([x - 6, 804, x - 6 + w, 816], 6, fill=GOLD)
            else:
                d.ellipse([x - 6, 804, x + 6, 816], fill=RING)
        # a small "get the app" code in the corner, except on the big QR slide
        if kind != "qr":
            q = qr_tile(130)
            if q:
                im.paste(q, (W - 60 - q.width + 30, 800), q)
                d.text((W - 125, 972), "Get the app", font=F(22, "Medium"), fill=SOFT, anchor="mt")

    def progress(self, im, d, t, pct, left=None):
        self.shown_pct += (pct - self.shown_pct) * 0.08     # glide towards the real value
        p = self.shown_pct
        label = "Setting up your display"
        f = F(34, "SemiBold")
        wl = f.getlength(label + "...")
        x = W // 2 - (wl + 110) / 2
        d.text((x, 860), label + "." * (int(t * 2) % 4), font=f, fill=WHITE)
        d.text((x + wl + 110, 860), "%d%%" % p, font=f, fill=GOLD, anchor="ra")
        bw = 900; bx = W // 2 - bw // 2; by = 922
        d.rounded_rectangle([bx, by, bx + bw, by + 10], 5, fill=RING)
        fw = int(bw * p / 100)
        if fw > 10:
            d.rounded_rectangle([bx, by, bx + fw, by + 10], 5, fill=GOLD)
            sx = (t * 260) % (fw + 240) - 120           # a light sweeping along the bar
            for k in range(-60, 61, 6):
                xx = sx + k
                if 5 <= xx <= fw - 5:
                    a = 1 - abs(k) / 60
                    col = tuple(int(g + (l - g) * a) for g, l in zip(GOLD, GOLD_LIGHT))
                    d.line([(bx + xx, by + 1), (bx + xx, by + 9)], fill=col, width=6)
        # change the minutes shown at most every 20 seconds, so the number doesn't flicker
        if left is not None and (t - getattr(self, "_left_at", -99) > 20 or not hasattr(self, "_left")):
            self._left, self._left_at = left, t
        lf = getattr(self, "_left", None) if left is not None else None
        if lf is None:
            msg = "Don't unplug the power. This takes about 20 minutes."
        elif lf < 90:
            msg = "Don't unplug the power. About a minute left."
        else:
            msg = "Don't unplug the power. About %d minutes left." % round(lf / 60)
        d.text((W // 2, 962), msg, font=F(26, "Regular"), fill=DIM, anchor="mt")

    def hotspot(self, im, d, t, now_t, run):
        """Full screen: ask for the phone hotspot (no feature slides)."""
        ssid = self.env.get("WIFI_SSID", "salah-e-waqt")
        online = os.path.exists(os.path.join(run, "online"))
        cx = W // 2
        if online:
            self.online_steps(im, d, t, run, ssid)
            return
        # phone with hotspot waves rising from it
        py = 338                                             # top of the phone
        d.rounded_rectangle([cx - 30, py, cx + 30, py + 100], 12, outline=GOLD, width=6)
        d.line([(cx - 11, py + 84), (cx + 11, py + 84)], fill=GOLD, width=5)
        for k in range(3):
            phase = (t * 0.9 - k * 0.33) % 1.0               # each wave lights up in turn
            a = 0.35 + 0.65 * max(0.0, math.sin(phase * math.pi))
            col = tuple(int(c * a + b * (1 - a)) for c, b in zip(GOLD, BG_TOP))
            r = 30 + k * 27
            d.arc([cx - r, py - 8 - r, cx + r, py - 8 + r], 225, 315, fill=col, width=7)
        d.text((cx, 480), "Turn on your phone hotspot", font=F(64, "Bold"), fill=WHITE, anchor="mt")
        d.text((cx, 566), "The display needs internet for one minute to send its setup email.",
               font=F(32, "Regular"), fill=SOFT, anchor="mt")
        # the three settings, in cards
        items = [("1", "Hotspot name", ssid), ("2", "Password", "None (open)"), ("3", "Mobile data", "On")]
        cw, gap, ch, top = 470, 40, 170, 655
        x0 = cx - (3 * cw + 2 * gap) // 2
        for i, (n, label, value) in enumerate(items):
            x = x0 + i * (cw + gap)
            d.rounded_rectangle([x, top, x + cw, top + ch], 22, fill=_mix(0.06), outline=RING, width=2)
            d.ellipse([x + 32, top + 32, x + 92, top + 92], fill=GOLD)
            d.text((x + 62, top + 62), n, font=F(32, "Bold"), fill=INK, anchor="mm")
            d.text((x + 116, top + 36), label, font=F(28, "Medium"), fill=SOFT)
            vf = F(46, "Bold")
            while vf.getlength(value) > cw - 64 and vf.size > 26:
                vf = F(vf.size - 2, "Bold")
            d.text((x + 32, top + 108), value, font=vf, fill=GOLD if i == 0 else WHITE)
        if read(os.path.join(run, "wifi")) == "joined":
            # on the hotspot, but no internet comes through it
            orange = (240, 160, 80)
            bw, by = 1180, 872
            d.rounded_rectangle([cx - bw // 2, by, cx + bw // 2, by + 100], 22,
                                fill=_mix(0.05), outline=orange, width=3)
            d.text((cx, by + 18), "Connected to \u201c%s\u201d, but there is no internet" % ssid,
                   font=F(32, "Bold"), fill=orange, anchor="mt")
            d.text((cx, by + 60), "Turn on mobile data on the phone. The display keeps trying by itself.",
                   font=F(26, "Regular"), fill=SOFT, anchor="mt")
        else:
            d.text((cx, 878), "The display connects by itself as soon as the hotspot is on.",
                   font=F(28, "Regular"), fill=SOFT, anchor="mt")
            d.text((cx, 930), "Setup finishes only after the display gets internet.",
                   font=F(26, "Regular"), fill=DIM, anchor="mt")

    def online_steps(self, im, d, t, run, ssid):
        """Hotspot is on: show each internet job (clock, email, Pi Connect) as it happens."""
        cx = W // 2
        if not hasattr(self, "_online_at"):
            self._online_at = t
        st = {k: read(os.path.join(run, "inet-" + k)) for k in ("clock", "email", "connect")}
        # setup keeps retrying until it gives up: only then show a job as not done
        final = os.path.exists(os.path.join(run, "internet-final"))
        for k, v in st.items():
            if v == "failed" and not final:
                st[k] = "retry"
        rows = [("net", "done", "Connected to the hotspot \u201c%s\u201d" % ssid, None)]
        rows.append(("clock", st["clock"] or "waiting", "Setting the exact time", "Time set"))
        rows.append(("email", st["email"] or "waiting", "Sending the setup email", "Setup email sent"))
        if st["connect"] != "skipped":
            rows.append(("connect", st["connect"] or "waiting", "Connecting to Pi Connect", "Pi Connect ready"))
        busy = [r for r in rows if r[1] in ("waiting", "running", "retry")]
        all_done = not busy
        # heading
        if all_done:
            ic = check_icon(t - getattr(self, "_done_at", t))
            if not hasattr(self, "_done_at"):
                self._done_at = t
            im.paste(ic, (cx - ic.width // 2, 365 - ic.height // 2), ic)
            d.text((cx, 455), "All done", font=F(64, "Bold"), fill=WHITE, anchor="mt")
            d.text((cx, 538), "You can turn off the hotspot now.", font=F(34, "Regular"), fill=SOFT, anchor="mt")
        else:
            # wifi waves, gently pulsing
            wy = 400
            for k in range(3):
                r = 34 + k * 30
                a = 0.55 + 0.45 * math.sin(t * 3 - k * 0.6)
                col = tuple(int(c * a + b_ * (1 - a)) for c, b_ in zip(GOLD, BG_TOP))
                d.arc([cx - r, wy - r, cx + r, wy + r], 225, 315, fill=col, width=8)
            d.ellipse([cx - 9, wy - 9, cx + 9, wy + 9], fill=GOLD)
            d.text((cx, 455), "Connected to the internet", font=F(64, "Bold"), fill=WHITE, anchor="mt")
            d.text((cx, 538), "Keep the hotspot on for a minute more.", font=F(34, "Regular"), fill=SOFT, anchor="mt")
        # the jobs, one per line
        top, rh, cw = 640, 76, 1000
        x0 = cx - cw // 2
        d.rounded_rectangle([x0 - 40, top - 26, x0 + cw + 40, top + rh * len(rows) + 6], 26,
                            fill=_mix(0.05), outline=RING, width=2)
        for i, (key, state, doing, done) in enumerate(rows):
            y = top + i * rh + rh // 2 - 12
            ix, iy, r = x0 + 26, y, 24
            if state == "done":
                d.ellipse([ix - r, iy - r, ix + r, iy + r], fill=GOLD)
                d.line([(ix - 11, iy + 1), (ix - 3, iy + 9), (ix + 12, iy - 8)], fill=INK, width=6, joint="curve")
                text, col = (done or doing), WHITE
            elif state in ("running", "retry"):
                d.ellipse([ix - r, iy - r, ix + r, iy + r], outline=RING, width=5)
                a0 = (t * 360) % 360
                d.arc([ix - r, iy - r, ix + r, iy + r], a0, a0 + 100, fill=GOLD, width=5)
                if state == "retry":
                    doing = {"clock": "Setting the exact time (trying again)",
                             "email": "Sending the setup email (trying again)",
                             "connect": "Connecting to Pi Connect (trying again)"}.get(key, doing)
                text, col = doing + "." * (int(t * 2) % 4), WHITE
            elif state == "failed":
                orange = (240, 160, 80)
                d.ellipse([ix - r, iy - r, ix + r, iy + r], outline=orange, width=5)
                d.line([(ix, iy - 11), (ix, iy + 3)], fill=orange, width=5)
                d.ellipse([ix - 3, iy + 8, ix + 3, iy + 14], fill=orange)
                text, col = {"email": "Email not sent yet, it will be sent later",
                             "connect": "Pi Connect not ready yet, it will try again later",
                             "clock": "Time not set yet, it will try again later"}.get(key, doing), SOFT
            else:
                d.ellipse([ix - r, iy - r, ix + r, iy + r], outline=RING, width=4)
                text, col = doing, DIM
            d.text((x0 + 80, iy), text, font=F(36, "Medium" if state in ("running", "retry") else "Regular"), fill=col, anchor="lm")
        if all_done:
            d.text((cx, top + rh * len(rows) + 40), "Next: the display restarts and shows the TV settings to check.",
                   font=F(28, "Regular"), fill=DIM, anchor="mt")

    def frame(self, mode, t, now_t, times, pkg, run):
        if mode != self.mode:
            self.mode = mode; self.mode_since = t
        im = self.base.copy(); d = ImageDraw.Draw(im)
        if mode == "installing":
            self.slides(im, d, t)
        if mode == "installing":
            pct = progress_pct(times, now_t, pkg)
            self.progress(im, d, t, pct, time_left(times, now_t, pct))
        elif mode == "internet":
            self.hotspot(im, d, t, now_t, run)
        elif mode == "error":
            failed = read(os.path.join(run, "error")) or (times[-1][0] if times else "")
            cx = W // 2; pulse = 0.5 + 0.5 * math.sin(t * 2.5)
            col = tuple(int(r + (255 - r) * 0.25 * pulse) for r in RED)
            d.ellipse([cx - 70, ICON_Y - 70, cx + 70, ICON_Y + 70], outline=col, width=8)
            d.line([(cx, ICON_Y - 40), (cx, ICON_Y + 15)], fill=col, width=10)
            d.ellipse([cx - 7, ICON_Y + 32, cx + 7, ICON_Y + 46], fill=col)
            d.text((cx, TEXT_Y + 10), "Setup couldn't finish", font=F(60, "Bold"), fill=WHITE, anchor="mt")
            d.text((cx, TEXT_Y + 100), "Unplug the power for 5 seconds and plug it back in to try again.",
                   font=F(32, "Regular"), fill=SOFT, anchor="mt")
            d.text((cx, 922), "If it happens again, send a photo of this screen.   Code: %s" % (failed or "?"),
                   font=F(26, "Regular"), fill=DIM, anchor="mt")
        else:  # finishing
            el = t - self.mode_since
            ic = check_icon(el)
            im.paste(ic, (W // 2 - ic.width // 2, ICON_Y - ic.height // 2), ic)
            a = ease_out((el - 0.5) / 0.6); dy = int((1 - a) * 30)
            lay = Image.new("RGBA", (1400, 160), (0, 0, 0, 0)); ld = ImageDraw.Draw(lay)
            ld.text((700, 0), "Your display is ready", font=F(60, "Bold"), fill=WHITE, anchor="mt")
            ld.text((700, 92), "Restarting" + "." * (int(t * 2) % 4), font=F(32, "Regular"), fill=SOFT, anchor="mt")
            lay = with_alpha(lay, a)
            im.paste(lay, (W // 2 - 700, TEXT_Y + 10 + dy), lay)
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
        if self.bpp == 16:   # RGB565, little-endian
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

KDSETMODE, KD_TEXT, KD_GRAPHICS = 0x4B3A, 0x00, 0x01
_tty = None

def console_off(tty="/dev/tty1"):
    """Stop the text console from drawing on the TV while the setup screen runs.

    Boot messages, cloud-init and setup commands still print to tty1; in text
    mode the console redraws them over our picture, which looks like blinking.
    In graphics mode the console keeps its text but draws nothing. The mode
    stays until the restart at the end of setup, so no text flashes in between.
    """
    global _tty
    try:
        import fcntl
        _tty = os.open(tty, os.O_RDWR | os.O_NOCTTY)
        fcntl.ioctl(_tty, KDSETMODE, KD_GRAPHICS)
    except OSError as e:
        sys.stderr.write("screen: console stays in text mode: %r\n" % (e,))

def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "--demo":
        return demo(sys.argv[2], sys.argv[3])
    if len(sys.argv) >= 5 and sys.argv[1] == "--video":
        return video(sys.argv[2], sys.argv[3], float(sys.argv[4]))
    try:
        open("/sys/class/graphics/fbcon/cursor_blink", "w").write("0")
    except OSError:
        pass
    console_off()
    scene = Scene(load_env()); fb = None
    times, pkg, mode, last_poll = [], (0, 0), "installing", -9.0
    start = time.monotonic()
    while True:
        t0 = time.monotonic()
        try:
            if fb is None:
                fb = FB()
            if t0 - last_poll >= 1.0:                    # setup state: once a second
                times = stage_times() or [("check", time.time())]
                pkg = package_progress()
                mode = read(os.path.join(RUN, "mode"), "installing")
                last_poll = t0
            fb.show(scene.frame(mode, t0 - start, time.time(), times, pkg, RUN))
        except Exception as e:  # never die: the screen is only a helper
            sys.stderr.write("screen: %r\n" % (e,)); fb = None
            time.sleep(3)
        time.sleep(max(0.0, 1.0 / FPS - (time.monotonic() - t0)))

def _sample(mode, run):
    env = {"WIFI_SSID": "salah-e-waqt",
           "MOSQUE_NAME": "Masjid and Madarsa Rahemania Talimul Quran Committee, Mahendra Nagar, Nagpur"}
    now = time.time()
    times = [("check", now - 600), ("packages", now - 588), ("clone", now - 290), ("python", now - 270)]
    if mode == "internet":
        open(os.path.join(run, "deadline"), "w").write(str(now + 872))
    if mode == "error":
        open(os.path.join(run, "error"), "w").write("packages")
    return env, times, (0, 0)

def demo(mode, out):
    import tempfile
    run = tempfile.mkdtemp()
    env, times, pkg = _sample(mode, run)
    sc = Scene(env); sc.shown_pct = 62
    sc.frame(mode, 0.0, time.time(), times, pkg, run)
    sc.frame(mode, 3.0, time.time(), times, pkg, run).save(out)
    print("wrote", out)

def video(mode, outdir, secs):
    import tempfile
    run = tempfile.mkdtemp(); os.makedirs(outdir, exist_ok=True)
    env, times, pkg = _sample(mode, run)
    sc = Scene(env); sc.shown_pct = 0 if mode == "installing" else 60
    n = int(secs * FPS); t_start = time.time(); worst = 0
    for k in range(n):
        a = time.monotonic()
        im = sc.frame(mode, k / FPS, t_start + k / FPS, times, pkg, run)
        worst = max(worst, time.monotonic() - a)
        im.save(os.path.join(outdir, "f%05d.png" % k), compress_level=1)
    print("frames", n, "slowest frame %.0f ms" % (worst * 1000))

if __name__ == "__main__":
    main()
