#!/usr/bin/env python3
"""Draw the setup screen's Urdu slide text into firstboot/screen/img/ur/.

The Pi may not be able to shape Urdu (Pillow needs libraqm), so the Urdu is
drawn here once, as pictures. Run after changing URDU in screen.py:
    python3 tools/urdu/render_urdu.py
Needs Pillow with raqm (check: python3 -c "from PIL import features; print(features.check('raqm'))").
"""
import glob, os, sys
from PIL import Image, ImageDraw, ImageFont, features

HERE = os.path.dirname(os.path.abspath(__file__))
SCREEN = os.path.join(HERE, "..", "..", "firstboot", "screen")
sys.path.insert(0, SCREEN)
import screen  # noqa: E402

if not features.check("raqm"):
    sys.exit("Pillow here has no raqm: Urdu would come out broken")

FONT = os.path.join(HERE, "NotoNastaliqUrdu.ttf")

def font(size, weight):
    f = ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.RAQM)
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass
    return f

def wrap(text, f, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if cur and f.getlength(t, direction="rtl") > width:
            lines.append(cur); cur = w
        else:
            cur = t
    return lines + ([cur] if cur else [])

def balanced(text, f, width):
    """Wrap, then narrow the lines while the count stays the same, so the last line isn't a lone word."""
    lines = wrap(text, f, width)
    if len(lines) < 2:
        return lines
    best = lines
    for w in range(width, width // 2, -10):
        l2 = wrap(text, f, w)
        if len(l2) != len(lines):
            break
        best = l2
    return best

def draw(text, size, weight, color, width, lh):
    f = font(size, weight)
    lines = balanced(text, f, width)
    w = int(max(f.getlength(l, direction="rtl") for l in lines)) + 8
    im = Image.new("RGBA", (w, int(lh * len(lines)) + int(size * 0.9)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for n, l in enumerate(lines):          # each line right-aligned, as Urdu reads
        d.text((w - 4, int(size * 0.35) + n * lh), l, font=f, fill=color, anchor="ra",
               direction="rtl", language="ur")
    bb = im.getbbox()
    return im.crop((0, max(0, bb[1] - 2), w, min(im.height, bb[3] + 4)))

out = os.path.join(SCREEN, "img", "ur")
os.makedirs(out, exist_ok=True)
for f in glob.glob(os.path.join(out, "*.png")):
    os.remove(f)
for i, ((kind, _t, _b), (title, body)) in enumerate(zip(screen.SLIDES, screen.URDU)):
    pic = kind.startswith("pic:") or kind == "qr"
    # each Urdu slide stands alone, so its words are as big as the English ones
    draw(title, 54, 700, screen.WHITE, 740 if pic else 1300, 104).save(os.path.join(out, "s%02d-t.png" % i))
    if kind == "steps":
        for n, step in enumerate(body.split("|")):
            draw(step, 38, 500, screen.WHITE, 1100, 76).save(os.path.join(out, "s%02d-%d.png" % (i, n + 1)))
        continue
    draw(body, 36, 400, screen.SOFT, 760 if pic else 1300, 74).save(os.path.join(out, "s%02d-b.png" % i))
print("drew", len(glob.glob(os.path.join(out, "*.png"))), "pictures in", os.path.normpath(out))
