# -*- coding: utf-8 -*-
"""Squad poster, drawn with Pillow. No browser, no Chromium.

One poster per team: tournament header, team row with owner panel, icon
players, squad members grid, sponsors and the AuctionChamp footer.

The atmosphere (night sky, floodlights, grass or arena floor) is a generated
background plate per sport in ``static/src/img/squad``. Everything that carries
data is drawn here, so names, logos and photos are always the real ones.
Presentation only: nothing here sells a player, bids, or changes a purse.
"""
import math
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W = 1080
_RES = Image.LANCZOS
# Reserved / icon photos stay a little larger than the rest of the squad:
# other tier = 10, reserved tier = 12.
_SQUAD_PHOTO = 10.0
_RESERVED_PHOTO = 12.0
_ICON_CARD_REF_W = 306.0

_MOD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_IMG = os.path.join(_MOD, 'static', 'src', 'img', 'squad')
_FONT_DIR = os.path.normpath(os.path.join(
    _MOD, '..', 'auction_module', 'static', 'src', 'assets', 'fonts'))
_BRAND = os.path.normpath(os.path.join(
    _MOD, '..', 'auction_module', 'static', 'src', 'img', 'player_card', 'brand_logo_white.png'))

BOLD = 'Montserrat-Bold.ttf'
SEMI = 'Montserrat-SemiBold.ttf'

_font_cache = {}
_bg_cache = {}
_brand_cache = {}


# ── fonts and colour ─────────────────────────────────────────────────────────
def font(name, size):
    key = (name, int(size))
    f = _font_cache.get(key)
    if f is None:
        try:
            f = ImageFont.truetype(os.path.join(_FONT_DIR, name), int(size))
        except Exception:
            f = ImageFont.load_default()
        _font_cache[key] = f
    return f


def fa(size):
    return font('fontawesome-webfont.ttf', size)


def hex_rgb(value, fallback=(16, 88, 176)):
    text = (value or '').strip().lstrip('#')
    if len(text) == 3:
        text = ''.join(ch * 2 for ch in text)
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return fallback


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rgb_to_hsv_u8(rgb):
    r, g, b = [x / 255.0 for x in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d == 0:
        h = 0.0
    elif mx == r:
        h = ((g - b) / d) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    h = h / 6.0
    s = 0 if mx == 0 else d / mx
    return h * 255.0, s * 255.0, mx * 255.0


class Palette(object):
    """Theme colours. The blue / gold defaults match the reference posters."""

    def __init__(self, ink, bright, key=''):
        self.key = key or ''
        self.ink = hex_rgb(ink, (16, 88, 176))
        self.gold = hex_rgb(bright, (245, 166, 35))
        self.gold_hi = mix(self.gold, (255, 255, 255), 0.62)
        self.gold_mid = mix(self.gold, (255, 255, 255), 0.12)
        self.gold_lo = mix(self.gold, (0, 0, 0), 0.38)
        dark = (2, 8, 22) if self.key != 'cherry' else (10, 2, 4)
        self.navy = mix(self.ink, dark, 0.80)
        self.navy_top = mix(self.ink, dark, 0.62)
        self.navy_deep = mix(self.ink, dark, 0.90)
        self.blue = mix(self.ink, (255, 255, 255), 0.10)
        self.blue_dark = mix(self.ink, dark, 0.45)
        self.tone = mix(self.ink, dark, 0.70)
        self.silver = ((255, 255, 255), (206, 214, 232))


# ── drawing primitives ───────────────────────────────────────────────────────
def vgrad(size, top, bottom):
    w, h = size
    col = Image.new('RGBA', (1, max(1, h)))
    px = col.load()
    for y in range(h):
        t = y / float(max(1, h - 1))
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    return col.resize((w, h))


def comp(canvas, layer, x, y):
    """alpha_composite that tolerates offsets outside the canvas."""
    x, y = int(x), int(y)
    if x < 0 or y < 0:
        layer = layer.crop((max(0, -x), max(0, -y), layer.width, layer.height))
        x, y = max(0, x), max(0, y)
    if x >= canvas.width or y >= canvas.height or layer.width <= 0 or layer.height <= 0:
        return
    canvas.alpha_composite(layer, (x, y))


def put(canvas, layer, cx=None, cy=None, x=None, y=None, glow=None, glow_r=8, glow_a=0.9):
    if cx is not None:
        x = int(cx - layer.width / 2)
    if cy is not None:
        y = int(cy - layer.height / 2)
    if glow:
        pad = 2 * glow_r
        mask = Image.new('L', (layer.width + 2 * pad, layer.height + 2 * pad), 0)
        mask.paste(layer.split()[-1], (pad, pad))
        mask = mask.filter(ImageFilter.GaussianBlur(glow_r)).point(
            lambda a: min(255, int(a * glow_a * 1.6)))
        g = Image.new('RGBA', mask.size, tuple(glow) + (255,))
        g.putalpha(mask)
        comp(canvas, g, x - pad, y - pad)
    comp(canvas, layer, x, y)


def glow_mask(canvas, mask, x, y, color, radius, strength):
    pad = int(radius * 3)
    g = Image.new('L', (mask.width + 2 * pad, mask.height + 2 * pad), 0)
    g.paste(mask, (pad, pad))
    g = g.filter(ImageFilter.GaussianBlur(radius)).point(lambda a: min(255, int(a * strength)))
    layer = Image.new('RGBA', g.size, tuple(color) + (255,))
    layer.putalpha(g)
    comp(canvas, layer, x - pad, y - pad)


def text_img(text, fnt, fill=None, grad=None, spacing=0, shear=0.0, stroke=0,
             stroke_col=(0, 0, 0), bold=0, pad=24):
    """Tight RGBA text layer: gradient or flat fill, outline, italic shear, letter spacing."""
    text = text or ''
    widths = [fnt.getlength(c) for c in text] if spacing else None
    tw = int(sum(widths) + spacing * max(0, len(text) - 1)) if spacing else int(fnt.getlength(text))
    asc, desc = fnt.getmetrics()
    size = (tw + 2 * pad, asc + desc + 2 * pad)
    mask = Image.new('L', size, 0)
    d = ImageDraw.Draw(mask)
    if spacing:
        x = pad
        for ch, cw in zip(text, widths):
            d.text((x, pad), ch, font=fnt, fill=255)
            x += cw + spacing
    else:
        d.text((pad, pad), text, font=fnt, fill=255)
    if bold:
        mask = mask.filter(ImageFilter.MaxFilter(2 * bold + 1))
    if shear:
        cy = size[1] / 2.0
        mask = mask.transform(size, Image.AFFINE, (1, shear, -shear * cy, 0, 1, 0),
                              resample=Image.BICUBIC)
    outline = mask.filter(ImageFilter.MaxFilter(2 * stroke + 1)) if stroke else None
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    if outline is not None:
        o = Image.new('RGBA', size, tuple(stroke_col) + (255,))
        o.putalpha(outline)
        layer.alpha_composite(o)
    if grad:
        f = vgrad(size, grad[0], grad[1])
    else:
        f = Image.new('RGBA', size, tuple(fill or (255, 255, 255)) + (255,))
    f.putalpha(mask)
    layer.alpha_composite(f)
    bbox = (outline or mask).getbbox()
    return layer.crop(bbox) if bbox else layer


def fit_font(text, max_w, start, minimum, name=BOLD, spacing=0, shear=0.0):
    size = int(start)
    while size > minimum:
        f = font(name, size)
        if f.getlength(text) + spacing * max(0, len(text) - 1) + shear * size * 0.8 <= max_w:
            return f
        size -= 1
    return font(name, int(minimum))


def wrap_words(text, fnt, max_w, spacing=0):
    """Greedy word wrap. Returns the lines (a single long word is never split)."""
    words = (text or '').split()
    lines, cur = [], ''
    for word in words:
        trial = (cur + ' ' + word).strip()
        width = fnt.getlength(trial) + spacing * max(0, len(trial) - 1)
        if cur and width > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def rr_pts(x0, y0, x1, y1, r, n=7):
    """Polygon approximating a rounded rectangle."""
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for i in range(n + 1):
            a = math.radians(a0 + 90.0 * i / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def poly_mask(size, pts, ss=3):
    w, h = size
    m = Image.new('L', (w * ss, h * ss), 0)
    ImageDraw.Draw(m).polygon([(x * ss, y * ss) for x, y in pts], fill=255)
    return m.resize((w, h), _RES)


def panel(canvas, pts, fill=None, edge=None, edge_w=3, glow=None, glow_r=12, glow_a=0.8,
          sheen=0.0, ss=3):
    """Polygon with gradient fill, gradient edge, glow and a soft top sheen."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    m = int(edge_w + 3)
    x0, y0 = int(min(xs)) - m, int(min(ys)) - m
    w, h = int(max(xs)) - x0 + m, int(max(ys)) - y0 + m
    sp = [((x - x0) * ss, (y - y0) * ss) for x, y in pts]
    big = (w * ss, h * ss)
    layer = Image.new('RGBA', big, (0, 0, 0, 0))
    body = Image.new('L', big, 0)
    ImageDraw.Draw(body).polygon(sp, fill=255)
    if fill:
        f = vgrad(big, fill[0], fill[1])
        a = body
        if len(fill) > 2:               # optional constant alpha
            a = body.point(lambda v: int(v * fill[2]))
        f.putalpha(a)
        layer.alpha_composite(f)
        if sheen:
            sh = Image.new('RGBA', big, (255, 255, 255, 0))
            sd = ImageDraw.Draw(sh)
            hh = int(big[1] * 0.45)
            for yy in range(hh):
                sd.line([(0, yy), (big[0], yy)],
                        fill=(255, 255, 255, int(255 * sheen * (1 - yy / float(hh)))))
            sh.putalpha(ImageChops.multiply(sh.split()[-1], body))
            layer.alpha_composite(sh)
    ring = None
    if edge:
        ring = Image.new('L', big, 0)
        ImageDraw.Draw(ring).line(sp + [sp[0]], fill=255, width=int(edge_w * ss), joint='curve')
        e = vgrad(big, edge[0], edge[1])
        e.putalpha(ring)
        layer.alpha_composite(e)
    layer = layer.resize((w, h), _RES)
    if glow:
        gm = (ring or body).resize((w, h), _RES)
        glow_mask(canvas, gm, x0, y0, glow, glow_r, glow_a)
    comp(canvas, layer, x0, y0)
    return x0, y0


def paste_in_shape(canvas, img, pts, fade_bottom=0.0):
    """Paste ``img`` (RGB, already the bbox size of ``pts``) through the polygon."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0 = int(min(xs)), int(min(ys))
    w, h = int(max(xs)) - x0, int(max(ys)) - y0
    mask = poly_mask((w, h), [(x - x0, y - y0) for x, y in pts])
    layer = img.convert('RGBA').resize((w, h), _RES)
    layer.putalpha(mask)
    canvas.alpha_composite(layer, (x0, y0))
    return x0, y0, w, h


# ── photos ───────────────────────────────────────────────────────────────────
def open_image(raw):
    if not raw:
        return None
    try:
        im = Image.open(BytesIO(raw))
        im = ImageOps.exif_transpose(im)
        im.load()
        return im
    except Exception:
        return None


def person_crop(im, face, w, h, face_h=0.40, cy_frac=0.40, cx_frac=0.5):
    """Face-led crop with the aspect of w:h; falls back to a high centre crop."""
    im = im.convert('RGB')
    iw, ih = im.size
    ratio = w / float(h)
    if face:
        fx, fy, fw, fh = face
        cx, cy = fx + fw / 2.0, fy + fh / 2.0
        ch = fh / max(0.05, face_h)
        cw = ch * ratio
        if cw > iw:
            cw = float(iw)
            ch = cw / ratio
        if ch > ih:
            ch = float(ih)
            cw = ch * ratio
        x0 = cx - cx_frac * cw
        y0 = cy - cy_frac * ch
    else:
        cw, ch = float(iw), iw / ratio
        if ch > ih:
            ch = float(ih)
            cw = ch * ratio
        x0 = (iw - cw) / 2.0
        y0 = (ih - ch) * 0.08
    x0 = max(0.0, min(x0, iw - cw))
    y0 = max(0.0, min(y0, ih - ch))
    out = im.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch)))
    return out.resize((int(w), int(h)), _RES)


def silhouette(w, h, pal):
    """Placeholder when a player has no photo."""
    im = vgrad((w, h), pal.navy_top, pal.navy_deep).convert('RGB')
    d = ImageDraw.Draw(im)
    gl = '\uf007'
    fnt = fa(int(min(w, h) * 0.62))
    bb = d.textbbox((0, 0), gl, font=fnt)
    d.text(((w - (bb[2] - bb[0])) / 2 - bb[0], h * 0.30 - bb[1]), gl, font=fnt,
           fill=mix(pal.navy_top, (255, 255, 255), 0.16))
    return im


def get_face(finder, im):
    if finder is None or im is None:
        return None
    try:
        box = finder(im.convert('RGB'))
    except Exception:
        return None
    if not box or len(box) != 4:
        return None
    x, y, w, h = (float(v) for v in box)
    if w <= 1 or h <= 1:
        return None
    return x, y, w, h


def prepared_photo(raw, finder, w, h, pal, **kw):
    im = open_image(raw)
    if im is None:
        return silhouette(int(w), int(h), pal)
    small = im.copy()
    small.thumbnail((900, 900), _RES)
    return person_crop(small, get_face(finder, small), w, h, **kw)


# ── logos: sit on the poster, no box ─────────────────────────────────────────
def _feather(rgba):
    w, h = rgba.size
    m = Image.new('L', (w, h), 0)
    r = max(4, int(min(w, h) * 0.06))
    ImageDraw.Draw(m).rounded_rectangle((r, r, w - r, h - r), radius=r * 2, fill=255)
    m = m.filter(ImageFilter.GaussianBlur(r * 0.7))
    out = rgba.copy()
    out.putalpha(ImageChops.multiply(out.split()[-1], m))
    return out


def blend_logo(im):
    """RGBA logo with a plain backdrop removed so it sits straight on the poster."""
    import numpy as np
    rgba = im.convert('RGBA')
    w, h = rgba.size
    if rgba.split()[-1].getextrema()[0] < 40:
        return rgba
    arr = np.frombuffer(rgba.convert('RGB').tobytes(), dtype=np.uint8).reshape((h, w, 3)).astype(np.int32)
    ins = max(3, int(min(w, h) * 0.012))      # skip a hairline frame at the very edge
    border = np.concatenate([arr[ins], arr[-1 - ins], arr[:, ins], arr[:, -1 - ins]])
    bg = np.median(border, axis=0)
    if (np.abs(border - bg).sum(axis=1) < 60).mean() < 0.80:
        return _feather(rgba)
    dist = np.abs(arr - bg).sum(axis=2)
    try:
        import cv2
        near = (dist < 70).astype(np.uint8)
        near[:ins, :] = 1
        near[-ins:, :] = 1
        near[:, :ins] = 1
        near[:, -ins:] = 1
        padded = np.pad(near, 1, constant_values=1)
        ff = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
        cv2.floodFill(padded, ff, (0, 0), 2, flags=4)
        back = padded[1:-1, 1:-1] == 2
    except Exception:
        return _feather(rgba)
    a = np.where(back, 0, 255).astype(np.uint8)
    soft = Image.frombytes('L', (w, h), a.tobytes())
    soft = soft.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.1))
    out = rgba.copy()
    out.putalpha(soft)
    return out


def mean_luma(rgba):
    import numpy as np
    sm = rgba.copy()
    sm.thumbnail((96, 96))
    a = np.frombuffer(sm.tobytes(), dtype=np.uint8).reshape((sm.height, sm.width, 4)).astype(np.float32)
    wgt = a[..., 3] / 255.0
    if wgt.sum() < 1:
        return 128.0
    lum = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    return float((lum * wgt).sum() / wgt.sum())


def place_logo(canvas, raw, box, center):
    logo = open_image(raw)
    if logo is None:
        return False
    logo = blend_logo(logo)
    bb = logo.split()[-1].point(lambda a: 255 if a > 24 else 0).getbbox()
    if bb:
        logo = logo.crop(bb)
    logo = ImageOps.contain(logo, box, _RES)
    pad = 30
    src = Image.new('L', (logo.width + 2 * pad, logo.height + 2 * pad), 0)
    src.paste(logo.split()[-1], (pad, pad))
    if mean_luma(logo) < 105:
        halo = src.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(5))
        halo = halo.point(lambda v: min(255, int(v * 0.95)))
        col = (246, 244, 238)
    else:
        halo = src.filter(ImageFilter.GaussianBlur(9)).point(lambda v: min(255, int(v * 0.8)))
        col = (0, 0, 0)
    layer = Image.new('RGBA', src.size, col + (255,))
    layer.putalpha(halo)
    ox, oy = int(center[0] - layer.width / 2), int(center[1] - layer.height / 2)
    comp(canvas, layer, ox, oy)
    comp(canvas, logo, ox + pad, oy + pad)
    return True


# ── background plate ─────────────────────────────────────────────────────────
def _grade_blue(im, ink):
    """Turn the blue plate toward the tournament ink. Grass and orange stay as they are."""
    import numpy as np
    th, ts, tv = rgb_to_hsv_u8(ink)
    if abs(th - 151.0) < 6 and ts > 150:
        return im                                  # already the default blue
    him = im.convert('HSV')
    hsv = np.frombuffer(him.tobytes(), dtype=np.uint8).reshape((him.height, him.width, 3)).astype(np.float32)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    sel = ((h >= 118) & (h <= 190) & (s > 45)).astype(np.uint8) * 255
    wimg = Image.frombytes('L', (im.width, im.height), sel.tobytes()).filter(ImageFilter.GaussianBlur(3))
    wgt = np.frombuffer(wimg.tobytes(), dtype=np.uint8).reshape((im.height, im.width)).astype(np.float32) / 255.0
    delta = (th - 151.0 + 127.5) % 255.0 - 127.5
    h2 = np.mod(h + wgt * delta, 255.0)
    sat_k = max(0.10, min(1.15, ts / 215.0))
    s2 = s * (1 - wgt) + s * sat_k * wgt
    v_k = 0.80 + 0.35 * min(1.0, tv / 230.0)
    v2 = v * (1 - wgt) + v * v_k * wgt
    out = np.clip(np.stack([h2, s2, v2], axis=-1), 0, 255).astype(np.uint8)
    return Image.frombytes('HSV', (im.width, im.height), out.tobytes()).convert('RGB')


def build_background(sport, height, pal):
    name = {'football': 'football', 'kabaddi': 'kabaddi', 'kabbadi': 'kabaddi',
            'badminton': 'badminton'}.get((sport or '').lower(), 'cricket')
    key = (name, pal.ink)
    plate = _bg_cache.get(key)
    if plate is None:
        try:
            plate = Image.open(os.path.join(_IMG, 'bg_%s.jpg' % name)).convert('RGB')
        except Exception:
            plate = vgrad((W, 1440), pal.navy_top, pal.navy).convert('RGB')
        if plate.width != W:
            plate = plate.resize((W, int(plate.height * W / float(plate.width))), _RES)
        plate = _grade_blue(plate, pal.ink)
        _bg_cache[key] = plate
    src_h = plate.height
    top_h, bot_h = 540, 340
    need = height - top_h - bot_h
    if need < 40:
        return plate.resize((W, height), _RES).convert('RGBA')
    out = Image.new('RGB', (W, height))
    out.paste(plate.crop((0, 0, W, top_h)), (0, 0))
    mid = plate.crop((0, top_h, W, src_h - bot_h)).resize((W, need), _RES)
    out.paste(mid, (0, top_h))
    out.paste(plate.crop((0, src_h - bot_h, W, src_h)), (0, height - bot_h))
    return out.convert('RGBA')


# ── small drawn elements ─────────────────────────────────────────────────────
def crown(width, pal):
    ss = 4
    w, h = 220 * ss, 120 * ss
    mask = Image.new('L', (w, h), 0)
    d = ImageDraw.Draw(mask)
    s = ss
    d.polygon([(14 * s, 96 * s), (14 * s, 38 * s), (62 * s, 70 * s), (110 * s, 14 * s),
               (158 * s, 70 * s), (206 * s, 38 * s), (206 * s, 96 * s)], fill=255)
    for cx, cy, r in ((14, 32, 11), (62, 62, 8), (110, 8, 12), (158, 62, 8), (206, 32, 11)):
        d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), fill=255)
    d.rectangle((10 * s, 96 * s, 210 * s, 116 * s), fill=255)
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    edge = mask.filter(ImageFilter.MaxFilter(5))
    dark = Image.new('RGBA', (w, h), mix(pal.gold_lo, (0, 0, 0), 0.5) + (255,))
    dark.putalpha(ImageChops.subtract(edge, mask))
    out.alpha_composite(dark)
    fill = vgrad((w, h), pal.gold_hi, pal.gold_lo)
    fill.putalpha(mask)
    out.alpha_composite(fill)
    return out.resize((width, int(width * 120 / 220.0)), _RES)


def gold_pill(canvas, cx, cy, w, h, pal, slant=18, glow=True):
    pts = [(cx - w / 2 + slant, cy - h / 2), (cx + w / 2, cy - h / 2),
           (cx + w / 2 - slant, cy + h / 2), (cx - w / 2, cy + h / 2)]
    panel(canvas, pts, fill=(pal.gold_hi, pal.gold_lo), edge=(mix(pal.gold_hi, (255, 255, 255), 0.5), pal.gold_mid),
          edge_w=2, glow=pal.gold if glow else None, glow_r=9, glow_a=0.5, sheen=0.45)


def fade_line(canvas, x0, x1, y, color, alpha=200, width=2, to_right=True):
    """Hairline that fades out toward one end."""
    w = int(abs(x1 - x0))
    if w < 4:
        return
    line = Image.new('RGBA', (w, width), color + (255,))
    ramp = Image.new('L', (w, 1), 0)
    rp = ramp.load()
    for x in range(w):
        t = x / float(w - 1)
        rp[x, 0] = int(alpha * (t if to_right else 1 - t))
    line.putalpha(ramp.resize((w, width)))
    comp(canvas, line, min(x0, x1), y - width // 2)


def vline(canvas, x, y0, y1, alpha=210):
    h = int(y1 - y0)
    layer = Image.new('RGBA', (3, h), (0, 0, 0, 0))
    px = layer.load()
    for yy in range(h):
        a = int(alpha * math.sin(math.pi * yy / float(max(1, h - 1))) ** 0.8)
        px[1, yy] = (238, 242, 252, a)
        px[0, yy] = px[2, yy] = (238, 242, 252, a // 3)
    comp(canvas, layer, x - 1, y0)


def slashes(canvas, x, cy, pal, mirror=False):
    for i in range(2):
        bx = x + i * 13
        sk = [(bx, cy + 14), (bx + 8, cy + 14), (bx + 17, cy - 14), (bx + 9, cy - 14)]
        panel(canvas, sk, fill=(pal.gold_hi, pal.gold_lo), glow=pal.gold, glow_r=5, glow_a=0.4)


# ── sections ─────────────────────────────────────────────────────────────────
def draw_header(canvas, d, pal):
    name = (d.get('tournament') or '').strip().upper()
    desc = (d.get('blurb') or '').strip()
    dates = (d.get('dates') or '').strip().upper()
    venue = (d.get('venue') or '').strip().upper()
    has_logo = place_logo(canvas, d.get('tournament_logo'), (210, 200), (150, 128))
    x0 = 300 if has_logo else 60
    if has_logo:
        vline(canvas, 278, 42, 216, 190)
    right_x = 1040
    desc_w = 0
    desc_lines = []
    if desc:
        dfont = None
        for size in (24, 22, 20, 18):
            dfont = font(SEMI, size)
            desc_lines = wrap_words(desc, dfont, 290)
            if len(desc_lines) <= 4:
                break
        desc_lines = desc_lines[:4]
        desc_w = 310
    title_right = right_x - (desc_w + 40 if desc_lines else 0)
    title_w = title_right - x0
    # title: largest size that wraps into at most three lines
    t_lines, t_font = [name], font(BOLD, 40)
    for size in range(60, 27, -2):
        f = font(BOLD, size)
        lines = wrap_words(name, f, title_w - 18, spacing=1)
        if len(lines) <= 3 and all(f.getlength(ln) + len(ln) <= title_w - 10 for ln in lines):
            t_lines, t_font = lines, f
            break
    else:
        t_lines = wrap_words(name, t_font, title_w - 18, spacing=1)[:3]
    lh = int(t_font.size * 1.16)
    block_h = lh * len(t_lines)
    cy0 = 128 - block_h / 2.0 + lh / 2.0
    for i, ln in enumerate(t_lines):
        t = text_img(ln, t_font, grad=pal.silver, spacing=1, shear=0.2, stroke=2,
                     stroke_col=pal.navy_deep, bold=1)
        yy = cy0 + i * lh
        put(canvas, t, x=x0 + 4, cy=yy + 3, glow=(0, 0, 0), glow_r=5, glow_a=0.55)
        put(canvas, t, x=x0, cy=yy)
    if desc_lines:
        dx = title_right + 20
        vline(canvas, dx, 52, 206, 190)
        dh = int(dfont.size * 1.32)
        top = 128 - dh * len(desc_lines) / 2.0 + dh / 2.0
        for i, ln in enumerate(desc_lines):
            t = text_img(ln, dfont, fill=(246, 249, 255), shear=0.08)
            put(canvas, t, x=dx + 22, cy=top + i * dh, glow=(0, 0, 0), glow_r=3, glow_a=0.35)
    # date | venue
    segs = []
    if dates:
        segs.append(('\uf073', dates))
    if venue:
        segs.append(('\uf041', venue))
    if segs:
        avail = right_x - x0
        size = 27
        while size > 14:
            rf = font(SEMI, size)
            tot = sum(fa(size).getlength(g) + 12 + rf.getlength(t) for g, t in segs) + (44 if len(segs) > 1 else 0)
            if tot <= avail:
                break
            size -= 1
        rf = font(SEMI, size)
        x = x0
        for i, (glyph, label) in enumerate(segs):
            ic = text_img(glyph, fa(size), fill=(255, 255, 255))
            tx = text_img(label, rf, fill=(246, 249, 255))
            put(canvas, ic, x=x, cy=262)
            x += ic.width + 12
            put(canvas, tx, x=x, cy=262)
            x += tx.width
            if i < len(segs) - 1:
                ImageDraw.Draw(canvas, 'RGBA').line([(x + 22, 248), (x + 22, 276)], fill=(255, 255, 255, 190), width=2)
                x += 44


def owner_panel(canvas, d, pal, box):
    x0, y0, x1, y1 = box
    pts = rr_pts(x0, y0, x1, y1, 30)
    panel(canvas, pts, fill=(pal.navy_top, pal.navy_deep), edge=(pal.gold_hi, pal.gold_lo),
          edge_w=3, glow=pal.gold, glow_r=12, glow_a=0.55, sheen=0.14)
    photo_w = 0
    if d.get('owner_photo_raw'):
        photo_w = 168
        im = prepared_photo(d['owner_photo_raw'], d.get('finder'), photo_w, y1 - y0 - 8, pal,
                            face_h=0.46, cy_frac=0.40)
        layer = im.convert('RGBA')
        panel_mask = poly_mask((int(x1 - x0), int(y1 - y0)), [(x - x0, y - y0) for x, y in pts])
        full = Image.new('RGBA', (int(x1 - x0), int(y1 - y0)), (0, 0, 0, 0))
        full.paste(layer, (int(x1 - x0 - photo_w - 4), 4))
        ramp = Image.new('L', (int(x1 - x0), 1), 255)
        rp = ramp.load()
        edge_x = int(x1 - x0 - photo_w - 4)
        for xx in range(int(x1 - x0)):
            if xx < edge_x:
                rp[xx, 0] = 0
            elif xx < edge_x + 34:
                rp[xx, 0] = int(255 * (xx - edge_x) / 34.0)
        a = ImageChops.multiply(full.split()[-1], ramp.resize(full.size))
        a = ImageChops.multiply(a, panel_mask)
        full.putalpha(a)
        comp(canvas, full, x0, y0)
        panel(canvas, pts, fill=None, edge=(pal.gold_hi, pal.gold_lo), edge_w=3)
    inner_w = (x1 - x0) - photo_w - 34
    cx = x0 + 20 + inner_w / 2.0
    pill = text_img('TEAM OWNER', font(BOLD, 18), fill=(24, 14, 0), spacing=1, shear=0.16)
    gold_pill(canvas, cx, y0 + 40, pill.width + 52, 32, pal, slant=12)
    put(canvas, pill, cx=cx, cy=y0 + 41)
    owner = (d.get('owner') or '').strip().upper()
    if owner:
        best = None
        for size in range(32, 15, -1):
            f = font(BOLD, size)
            lines = wrap_words(owner, f, inner_w)
            if len(lines) <= 2:
                best = (f, lines)
                break
        f, lines = best or (font(BOLD, 16), wrap_words(owner, font(BOLD, 16), inner_w)[:2])
        lh = int(f.size * 1.18)
        base = y0 + 84 + (lh if len(lines) == 1 else 0) * 0.5
        for i, ln in enumerate(lines):
            t = text_img(ln, f, grad=pal.silver, shear=0.16, bold=0)
            put(canvas, t, cx=cx, cy=base + i * lh + 14, glow=(0, 0, 0), glow_r=3, glow_a=0.5)


def draw_team(canvas, d, pal):
    cy = 418
    has_logo = place_logo(canvas, d.get('team_logo'), (232, 232), (150, cy))
    team = (d.get('team') or '').strip().upper()
    has_owner = bool((d.get('owner') or '').strip() or d.get('owner_photo_raw'))
    left = 300 if has_logo else 60
    right = 660 if has_owner else 1020
    if has_owner:
        owner_panel(canvas, d, pal, (704, cy - 88, 1040, cy + 88))
        vline(canvas, 682, cy - 80, cy + 80, 200)
    if not team:
        return
    words = team.split()
    lead, last = (' '.join(words[:-1]), words[-1]) if len(words) > 1 else ('', words[0])
    avail = right - left
    parts = [p for p in (lead, last) if p]
    size = 96
    while size > 30:
        f = font(BOLD, size)
        if all(f.getlength(p) + len(p) * 2 + 0.2 * size * 0.8 <= avail for p in parts):
            break
        size -= 2
    f = font(BOLD, size)
    lh = int(size * 1.02)
    cx = left + avail / 2.0
    top = cy - (lh * len(parts)) / 2.0 + lh / 2.0 - 6
    for i, p in enumerate(parts):
        is_last = (i == len(parts) - 1)
        grad = (pal.gold_hi, pal.gold_mid) if is_last else pal.silver
        t = text_img(p, f, grad=((255, 236, 170), (232, 150, 20)) if is_last else pal.silver,
                     spacing=2, shear=0.2, stroke=3, stroke_col=pal.navy_deep, bold=1)
        yy = top + i * lh
        put(canvas, t, cx=cx + 4, cy=yy + 6, glow=(0, 0, 0), glow_r=7, glow_a=0.6)
        put(canvas, t, cx=cx, cy=yy)
    # gold swoosh under the name
    sw_y = int(top + (len(parts) - 1) * lh + size * 0.62)
    fade_line(canvas, int(cx - avail * 0.42), int(cx), sw_y, pal.gold, 230, 3, True)
    fade_line(canvas, int(cx), int(cx + avail * 0.42), sw_y, pal.gold, 230, 3, False)


def section_banner(canvas, label, cy, pal, kind='gold'):
    f = font(BOLD, 31)
    t = text_img(label, f, fill=(22, 12, 0) if kind == 'gold' else (255, 255, 255),
                 spacing=3, shear=0.18, bold=1)
    w = t.width + 120
    h = 54
    cx = W / 2.0
    if kind == 'gold':
        gold_pill(canvas, cx, cy, w, h, pal, slant=22)
    else:
        pts = [(cx - w / 2 + 22, cy - h / 2), (cx + w / 2, cy - h / 2),
               (cx + w / 2 - 22, cy + h / 2), (cx - w / 2, cy + h / 2)]
        panel(canvas, pts, fill=(mix(pal.ink, (255, 255, 255), 0.18), mix(pal.ink, (0, 0, 0), 0.30)),
              edge=(mix(pal.ink, (255, 255, 255), 0.65), pal.ink), edge_w=2,
              glow=pal.ink, glow_r=12, glow_a=0.7, sheen=0.25)
    put(canvas, t, cx=cx + 2, cy=cy + 1)
    line_col = pal.gold_hi if kind == 'gold' else (214, 228, 250)
    fade_line(canvas, 50, int(cx - w / 2 - 54), cy, line_col, 230, 2, True)
    fade_line(canvas, int(cx + w / 2 + 54), 1030, cy, line_col, 230, 2, False)
    slashes(canvas, int(cx - w / 2 - 38), cy, pal)
    slashes(canvas, int(cx + w / 2 + 26), cy, pal, mirror=False)


def icon_badge(canvas, x, y, pal, scale=1.0):
    scale = max(0.45, float(scale or 1.0))
    w, h = max(52, int(round(96 * scale))), max(46, int(round(84 * scale)))
    inset = max(4, int(round(8 * scale)))
    tip = max(12, int(round(22 * scale)))
    pts = [(x, y + inset), (x + inset, y), (x + w - inset, y), (x + w, y + inset),
           (x + w, y + h - tip), (x + w / 2.0, y + h), (x, y + h - tip)]
    panel(canvas, pts, fill=((16, 16, 20), (4, 4, 6)), edge=(pal.gold_hi, pal.gold_lo),
          edge_w=max(2, int(round(3 * scale))), glow=pal.gold, glow_r=max(4, int(round(8 * scale))), glow_a=0.6)
    t1 = text_img('ICON', font(BOLD, max(12, int(round(24 * scale)))),
                  grad=(pal.gold_hi, pal.gold_mid), spacing=1, shear=0.14, bold=0)
    t2 = text_img('PLAYER', font(BOLD, max(9, int(round(15 * scale)))),
                  fill=(250, 250, 255), spacing=1, shear=0.14)
    put(canvas, t1, cx=x + w / 2.0, cy=y + int(round(32 * scale)))
    put(canvas, t2, cx=x + w / 2.0, cy=y + int(round(56 * scale)))
    cr = crown(max(28, int(round(52 * scale))), pal)
    put(canvas, cr, cx=x + w / 2.0, y=y - cr.height + max(4, int(round(8 * scale))),
        glow=pal.gold, glow_r=6, glow_a=0.4)


def icon_card(canvas, p, x, y, cw, ch, pal, finder):
    scale = max(0.45, cw / _ICON_CARD_REF_W)
    radius = max(12, int(round(26 * scale)))
    inner_r = max(10, int(round(22 * scale)))
    pts = rr_pts(x, y, x + cw, y + ch, radius)
    photo = prepared_photo(p.get('photo_raw'), finder, cw - 8, ch - 8, pal,
                           face_h=0.34, cy_frac=0.36, cx_frac=0.58)
    # card body then photo
    panel(canvas, pts, fill=(pal.navy_top, pal.navy_deep), glow=pal.gold,
          glow_r=max(8, int(round(16 * scale))), glow_a=0.55)
    inner = rr_pts(x + 4, y + 4, x + cw - 4, y + ch - 4, inner_r)
    paste_in_shape(canvas, photo, inner)
    # darken the lower third so the plate reads
    shade = Image.new('RGBA', (cw - 8, ch - 8), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    start = int((ch - 8) * 0.52)
    for yy in range(start, ch - 8):
        a = int(210 * ((yy - start) / float(ch - 8 - start)) ** 1.4)
        sd.line([(0, yy), (cw - 8, yy)], fill=pal.navy_deep + (a,))
    sh_mask = poly_mask((cw - 8, ch - 8), [(px - x - 4, py - y - 4) for px, py in inner])
    shade.putalpha(ImageChops.multiply(shade.split()[-1], sh_mask))
    comp(canvas, shade, x + 4, y + 4)
    # name plate + role bar
    name = (p.get('name') or '').upper()
    role = (p.get('role') or '').upper()
    plate_h = max(28, int(round(46 * scale)))
    role_h = max(18, int(round(30 * scale))) if role else 0
    plate_block = plate_h + role_h + max(8, int(round(16 * scale)))
    plate_y = y + ch - plate_block
    inset = max(10, int(round(22 * scale)))
    plate = [(x + inset, plate_y), (x + cw - inset, plate_y),
             (x + cw - inset - max(4, int(round(8 * scale))), plate_y + plate_h),
             (x + inset + max(4, int(round(8 * scale))), plate_y + plate_h)]
    panel(canvas, plate, fill=((20, 32, 66, ), pal.navy_deep, 0.92), edge=(pal.gold_hi, pal.gold_lo), edge_w=1)
    nf = fit_font(name, max(24, cw - int(round(90 * scale))), max(14, int(round(30 * scale))), 11, BOLD, 0, 0.16)
    nt = text_img(name, nf, fill=(255, 255, 255), shear=0.16)
    put(canvas, nt, cx=x + cw / 2.0, cy=plate_y + plate_h / 2.0)
    if role:
        bar_inset = max(16, int(round(40 * scale)))
        bar = [(x + bar_inset, plate_y + plate_h), (x + cw - bar_inset, plate_y + plate_h),
               (x + cw - bar_inset - max(6, int(round(12 * scale))), plate_y + plate_h + role_h),
               (x + bar_inset + max(6, int(round(12 * scale))), plate_y + plate_h + role_h)]
        panel(canvas, bar, fill=(pal.gold_hi, pal.gold_lo), edge=(pal.gold_hi, pal.gold_mid), edge_w=1,
              glow=pal.gold, glow_r=6, glow_a=0.4, sheen=0.4)
        rf = fit_font(role, max(20, cw - int(round(80 * scale))), max(11, int(round(21 * scale))), 9, BOLD, 1, 0.12)
        rt = text_img(role, rf, fill=(24, 14, 0), spacing=1, shear=0.12)
        put(canvas, rt, cx=x + cw / 2.0, cy=plate_y + plate_h + role_h / 2.0)
    panel(canvas, pts, fill=None, edge=(pal.gold_hi, pal.gold_lo), edge_w=max(2, int(round(4 * scale))))
    icon_badge(canvas, x + max(8, int(round(14 * scale))), y + max(18, int(round(40 * scale))), pal, scale=scale)


def squad_card(canvas, p, x, y, cw, ch, pal, finder):
    pts = rr_pts(x, y, x + cw, y + ch, 12, 6)
    # soft drop shadow
    shadow = poly_mask((cw + 24, ch + 24), [(px - x + 12, py - y + 12) for px, py in pts])
    shadow = shadow.filter(ImageFilter.GaussianBlur(5)).point(lambda v: int(v * 0.45))
    sh = Image.new('RGBA', shadow.size, (0, 0, 0, 255))
    sh.putalpha(shadow)
    comp(canvas, sh, x - 12, y - 8)
    panel(canvas, pts, fill=((244, 247, 252), (214, 222, 236)), edge=((255, 255, 255), (178, 192, 214)), edge_w=2)
    ph_h = int(ch * 0.74)
    photo = prepared_photo(p.get('photo_raw'), finder, cw - 8, ph_h, pal, face_h=0.36, cy_frac=0.40)
    top_pts = rr_pts(x + 4, y + 4, x + cw - 4, y + 4 + ph_h, 9, 5)
    paste_in_shape(canvas, photo, top_pts)
    # navy plate over the lower part of the photo
    py0 = y + int(ch * 0.62)
    plate = [(x + 4, py0 + 3), (x + cw - 4, py0), (x + cw - 4, y + ch - 13), (x + cw - 13, y + ch - 4),
             (x + 13, y + ch - 4), (x + 4, y + ch - 13)]
    panel(canvas, plate, fill=(pal.navy_top, pal.navy_deep, 0.96), edge=None)
    name = (p.get('name') or '').upper()
    nf = fit_font(name, cw - 14, max(11, int(cw * 0.125)), 8, BOLD, 0, 0.0)
    nt = text_img(name, nf, fill=(255, 255, 255))
    put(canvas, nt, cx=x + cw / 2.0, cy=y + int(ch * 0.755))
    role = (p.get('role') or '').upper()
    if role:
        rh = max(15, int(ch * 0.115))
        rf = fit_font(role, cw - 30, max(8, int(cw * 0.085)), 6, BOLD, 0, 0.0)
        rt = text_img(role, rf, fill=pal.navy_deep)
        rw = min(cw - 14, rt.width + 18)
        rpts = rr_pts(x + (cw - rw) / 2.0, y + ch - 4 - rh - 5, x + (cw + rw) / 2.0, y + ch - 9, rh / 2.0, 5)
        panel(canvas, rpts, fill=((255, 255, 255), (222, 230, 242)), edge=((255, 255, 255), (196, 208, 228)), edge_w=1)
        put(canvas, rt, cx=x + cw / 2.0, cy=y + ch - 9 - rh / 2.0 - 1)


def squad_rows(players, force_two_rows=False):
    """First row is the short one; fuller rows follow. At most nine per row.

    When ``force_two_rows`` is set (no icon players and the squad would
    otherwise sit on a single short row), split into two rows so cards can
    grow instead of looking like a thin strip across the poster.
    """
    n = len(players)
    if not n:
        return [], 0
    if force_two_rows and n >= 2:
        rows_n = 2
    else:
        rows_n = int(math.ceil(n / 9.0))
    per = int(math.ceil(n / float(rows_n)))
    first = n - per * (rows_n - 1)
    rows, idx = [players[:first]], first
    for _i in range(rows_n - 1):
        rows.append(players[idx:idx + per])
        idx += per
    return [r for r in rows if r], per


def _squad_photo_size(cw, ch):
    """Photo box inside a regular squad card."""
    return max(40, cw - 8), max(40, int(ch * 0.74))


def _reserved_card_size(sq_cw, sq_ch):
    """Reserved / icon card sized so its photo is 12/10 of a squad photo."""
    photo_w, photo_h = _squad_photo_size(sq_cw, sq_ch)
    ratio = _RESERVED_PHOTO / _SQUAD_PHOTO
    return int(round(photo_w * ratio)) + 8, int(round(photo_h * ratio)) + 8


def plan(d):
    """Geometry that fixes the poster height before anything is drawn."""
    icons = d.get('icons') or []
    players = d.get('players') or []
    sponsors = d.get('sponsors') or []
    g = {'gap': 22}
    y = 560
    squad = None
    if players:
        # No icons + only one default row → two larger rows so cards aren't tiny.
        force_two = (not icons) and 2 <= len(players) <= 9
        rows, per = squad_rows(players, force_two_rows=force_two)
        cw_cap = 190 if force_two else 150
        cw = min(cw_cap, int((W - 2 * 34 - (per - 1) * 9) / float(max(1, per))))
        ch = int(cw * 1.34)
        gap = 14 if force_two else 12
        squad = {
            'rows': rows, 'per': per, 'sq_cw': cw, 'sq_ch': ch, 'sq_gap': gap,
        }
    g['icons_banner'] = None
    if icons:
        if squad:
            g['icon_cw'], g['icon_ch'] = _reserved_card_size(squad['sq_cw'], squad['sq_ch'])
        else:
            g['icon_cw'], g['icon_ch'] = _reserved_card_size(150, int(150 * 1.34))
        g['icons_banner'] = y + 16
        y += 76
        g['icon_y0'] = y + 28           # room for the crown above the badge
        irows = int(math.ceil(len(icons) / 3.0))
        g['icon_rows'] = irows
        y = g['icon_y0'] + irows * g['icon_ch'] + (irows - 1) * g['gap'] + 30
    g['squad_banner'] = None
    g['rows'] = []
    if squad:
        g['squad_banner'] = y + 22
        y += 72
        g.update(squad)
        g['sq_y0'] = y + 6
        y = g['sq_y0'] + len(squad['rows']) * squad['sq_ch'] + (len(squad['rows']) - 1) * squad['sq_gap'] + 26
    if sponsors:
        g['spons_y'] = y + 4
        cols = min(len(sponsors), 5)
        rws = int(math.ceil(len(sponsors) / float(cols)))
        g['spons_cols'] = cols
        y += 40 + rws * 92 + 10
    g['footer_h'] = 168
    g['height'] = int(y + g['footer_h'] - 40)
    return g


def draw_icons(canvas, d, g, pal):
    icons = d['icons']
    section_banner(canvas, 'ICON PLAYERS', g['icons_banner'], pal, 'gold')
    cw, ch, gap = g['icon_cw'], g['icon_ch'], g['gap']
    for r in range(g['icon_rows']):
        row = icons[r * 3:(r + 1) * 3]
        total = len(row) * cw + (len(row) - 1) * gap
        x = (W - total) / 2.0
        y = g['icon_y0'] + r * (ch + gap)
        for p in row:
            icon_card(canvas, p, int(x), int(y), cw, ch, pal, d.get('finder'))
            x += cw + gap


def draw_squad(canvas, d, g, pal):
    section_banner(canvas, 'SQUAD MEMBERS', g['squad_banner'], pal, 'blue')
    cw, ch, gap = g['sq_cw'], g['sq_ch'], g['sq_gap']
    y = g['sq_y0']
    for row in g['rows']:
        total = len(row) * cw + (len(row) - 1) * 9
        x = (W - total) / 2.0
        for p in row:
            squad_card(canvas, p, int(x), int(y), cw, ch, pal, d.get('finder'))
            x += cw + 9
        y += ch + gap


def draw_sponsors(canvas, d, g, pal):
    sp = d.get('sponsors') or []
    cols = g['spons_cols']
    pw, ph, gap = 176, 74, 14
    y = g['spons_y']
    t = text_img('SPONSORS', font(BOLD, 18), fill=(235, 242, 255), spacing=4, shear=0.12)
    put(canvas, t, cx=W / 2.0, cy=y + 6)
    y += 30
    for r in range(int(math.ceil(len(sp) / float(cols)))):
        row = sp[r * cols:(r + 1) * cols]
        total = len(row) * pw + (len(row) - 1) * gap
        x = (W - total) / 2.0
        for s in row:
            pts = rr_pts(x, y, x + pw, y + ph, 14, 6)
            panel(canvas, pts, fill=((255, 255, 255), (232, 238, 248)), edge=((255, 255, 255), (190, 204, 226)),
                  edge_w=2, glow=(0, 0, 0), glow_r=8, glow_a=0.25)
            logo = open_image(s.get('logo_raw'))
            if logo is not None:
                lg = ImageOps.contain(logo.convert('RGBA'), (pw - 26, ph - 18), _RES)
                comp(canvas, lg, int(x + (pw - lg.width) / 2), int(y + (ph - lg.height) / 2))
            x += pw + gap
        y += ph + gap


def brand_color_logo(height):
    """AuctionChamp mark for the white footer band: blue icon, navy wordmark."""
    key = int(height)
    hit = _brand_cache.get(key)
    if hit is not None:
        return hit.copy()
    try:
        src = Image.open(_BRAND).convert('RGBA')
    except Exception:
        return None
    alpha = src.split()[-1]
    bb = alpha.getbbox()
    if bb:
        src = src.crop(bb)
        alpha = src.split()[-1]
    # icon = everything left of the first empty column
    w, h = src.size
    col_has = [alpha.crop((x, 0, x + 1, h)).getbbox() is not None for x in range(w)]
    split = 0
    seen = False
    for x in range(w):
        if col_has[x]:
            seen = True
        elif seen:
            split = x
            break
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    icon = vgrad((w, h), (46, 128, 255), (10, 60, 190))
    word = Image.new('RGBA', (w, h), (11, 27, 68, 255))
    icon.putalpha(alpha.crop((0, 0, w, h)).point(lambda v: v))
    word.putalpha(alpha)
    if split:
        mask_icon = Image.new('L', (w, h), 0)
        mask_icon.paste(255, (0, 0, split, h))
        icon.putalpha(ImageChops.multiply(alpha, mask_icon))
        word.putalpha(ImageChops.multiply(alpha, ImageOps.invert(mask_icon)))
    out.alpha_composite(word)
    out.alpha_composite(icon)
    out = out.resize((max(1, int(w * height / float(h))), int(height)), _RES)
    _brand_cache[key] = out
    return out.copy()


def draw_footer(canvas, g, pal):
    H = canvas.height
    top_c, top_e = 50, 88                       # band edge, relative to the last 200 rows
    big = Image.new('L', (W * 2, 400), 0)
    pts = []
    for i in range(0, W + 1, 6):
        t = abs(i - W / 2.0) / (W / 2.0)
        pts.append((i * 2, int((top_c + (top_e - top_c) * t ** 1.5) * 2)))
    pts += [(W * 2, 400), (0, 400)]
    ImageDraw.Draw(big).polygon(pts, fill=255)
    band = big.resize((W, 200), _RES)
    layer = vgrad((W, 200), (255, 255, 255), (222, 232, 246))
    layer.putalpha(band)
    glow_mask(canvas, band, 0, H - 200, (255, 255, 255), 10, 0.5)
    comp(canvas, layer, 0, H - 200)
    cy = H - 62
    pw = text_img('Powered by', font(BOLD, 24), fill=(14, 32, 84), shear=0.18, bold=0)
    logo = brand_color_logo(46)
    tag1 = text_img('The Ultimate Global Premier Sports', font(SEMI, 15), fill=(40, 58, 100))
    tag2 = text_img('Auction & Tournament Management Platform', font(SEMI, 15), fill=(40, 58, 100))
    gap = 26
    total = pw.width + gap + (logo.width if logo else 200) + 34 + max(tag1.width, tag2.width)
    x = int((W - total) / 2)
    put(canvas, pw, x=x, cy=cy)
    x += pw.width + gap
    if logo:
        put(canvas, logo, x=x, cy=cy)
        x += logo.width
    ImageDraw.Draw(canvas, 'RGBA').line([(x + 16, cy - 24), (x + 16, cy + 24)], fill=(14, 32, 84, 170), width=2)
    x += 34
    put(canvas, tag1, x=x, cy=cy - 11)
    put(canvas, tag2, x=x, cy=cy + 11)


def render(d, palette=None):
    """Return JPEG bytes for one team. ``d`` is the dict built by ``squad_poster_data``."""
    pal = palette or Palette(d.get('ink'), d.get('bright'), d.get('theme_key'))
    g = plan(d)
    canvas = build_background(d.get('sport'), g['height'], pal)
    draw_header(canvas, d, pal)
    draw_team(canvas, d, pal)
    if d.get('icons'):
        draw_icons(canvas, d, g, pal)
    if d.get('players'):
        draw_squad(canvas, d, g, pal)
    if d.get('sponsors'):
        draw_sponsors(canvas, d, g, pal)
    draw_footer(canvas, g, pal)
    out = BytesIO()
    canvas.convert('RGB').save(out, format='JPEG', quality=92, optimize=True, subsampling=0, dpi=(144, 144))
    return out.getvalue()
