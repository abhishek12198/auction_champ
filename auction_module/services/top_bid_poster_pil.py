# -*- coding: utf-8 -*-
"""Premium Top 5 Bids poster (1080x1350).

Drawn with Pillow in the proportions of the approved reference poster.
Static artwork (batsman, gavel, laurels, crown, rank emblems) lives in
static/src/img/top5/ref_*.  No sample player data is ever composited.
Presentation only.
"""
from __future__ import division

import base64
import math
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1350
_RES = Image.LANCZOS

_MOD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT = os.path.join(_MOD, 'static', 'src', 'assets', 'fonts')
_IMG = os.path.join(_MOD, 'static', 'src', 'img')
_TOP5 = os.path.join(_IMG, 'top5')
_STADIUM = os.path.join(_MOD, 'static', 'img', 'top5_stadium_night.jpg')
_BRAND = os.path.join(_IMG, 'player_card', 'brand_logo_white.png')

FONT = 'Montserrat-Bold.ttf'

_font_cache = {}
_asset_cache = {}


def font(name, size):
    key = (name, int(size))
    f = _font_cache.get(key)
    if f is None:
        try:
            f = ImageFont.truetype(os.path.join(_FONT, name), int(size))
        except Exception:
            f = ImageFont.load_default()
        _font_cache[key] = f
    return f


def _tw(fnt, text):
    text = text or ''
    try:
        return float(fnt.getlength(text))
    except Exception:
        try:
            box = fnt.getbbox(text)
            return float(box[2] - box[0]) if box else 0.0
        except Exception:
            try:
                return float(fnt.getsize(text)[0])
            except Exception:
                return float(len(text) * 10)


def fit_font(name, text, max_w, start, minimum=16, spacing=0, squeeze=1.0):
    size = start
    while size > minimum:
        f = font(name, size)
        if (_tw(f, text) + spacing * max(0, len(text) - 1)) * squeeze <= max_w:
            return f
        size -= 2
    return font(name, minimum)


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


def vgrad(size, top, bottom):
    w, h = size
    col = Image.new('RGBA', (1, max(1, h)))
    px = col.load()
    for y in range(h):
        t = y / float(max(1, h - 1))
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    return col.resize((w, h), _RES)


def metal_grad(size, hi, mid, lo):
    w, h = size
    stops = (
        (0.00, hi),
        (0.18, mix(hi, (255, 255, 255), 0.55)),
        (0.34, mid),
        (0.62, mix(mid, lo, 0.35)),
        (1.00, lo),
    )
    col = Image.new('RGBA', (1, max(1, h)))
    px = col.load()
    for y in range(h):
        t = y / float(max(1, h - 1))
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t0 <= t <= t1 or i == len(stops) - 2:
                u = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
                px[0, y] = tuple(int(c0[j] + (c1[j] - c0[j]) * u) for j in range(3)) + (255,)
                break
    return col.resize((w, h), _RES)


def text_img(text, fnt, fill=(255, 255, 255), spacing=0, shear=0.0, pad=28,
             stroke=0, squeeze=1.0):
    text = text or ''
    if spacing:
        widths = [_tw(fnt, c) for c in text]
        tw = int(sum(widths) + spacing * max(0, len(text) - 1))
    else:
        tw = int(_tw(fnt, text))
    try:
        asc, desc = fnt.getmetrics()
    except Exception:
        size = int(getattr(fnt, 'size', 12) or 12)
        asc, desc = size, max(2, size // 4)
    layer = Image.new('RGBA', (max(1, tw) + 2 * pad, asc + desc + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    fill4 = fill if len(fill) == 4 else tuple(fill) + (255,)
    kw = {'stroke_width': stroke, 'stroke_fill': fill4} if stroke else {}
    if spacing:
        x = pad
        for ch, ww in zip(text, widths):
            d.text((x, pad), ch, font=fnt, fill=fill4, **kw)
            x += ww + spacing
    else:
        d.text((pad, pad), text, font=fnt, fill=fill4, **kw)
    if shear:
        cy = layer.height / 2.0
        layer = layer.transform(
            layer.size, Image.AFFINE, (1, shear, -shear * cy, 0, 1, 0),
            resample=Image.BICUBIC)
    bbox = layer.getbbox()
    layer = layer.crop(bbox) if bbox else layer
    if squeeze != 1.0 and layer.width > 2:
        layer = layer.resize((max(1, int(layer.width * squeeze)), layer.height), _RES)
    return layer


def chrome_text(text, size, face_hi, face_lo, max_w=None, minimum=22, spacing=0,
                shear=0.20, extrude=2, stroke=2, squeeze=1.0, edge=None):
    fnt = (fit_font(FONT, text, max_w, size, minimum, spacing, squeeze)
           if max_w else font(FONT, size))
    kw = dict(spacing=spacing, shear=shear, stroke=stroke, squeeze=squeeze)
    face = text_img(text, fnt, fill=(255, 255, 255, 255), **kw)
    fill = metal_grad(face.size, face_hi, mix(face_hi, face_lo, 0.45), face_lo)
    fill.putalpha(face.split()[-1])
    pad = extrude + 8
    canvas = Image.new('RGBA', (face.width + pad * 2 + 4, face.height + pad * 2 + 4), (0, 0, 0, 0))
    edge = edge or mix(face_lo, (0, 0, 0), 0.55)
    # Soft drop shadow.
    sh = text_img(text, fnt, fill=(0, 0, 0, 255), **kw)
    sh_layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    sh_layer.alpha_composite(sh, (pad + extrude + 2, pad + extrude + 3))
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(2))
    sh_layer.putalpha(sh_layer.split()[-1].point(lambda a: min(255, int(a * 0.9))))
    canvas.alpha_composite(sh_layer)
    # Thin extrusion.
    for i in range(extrude, 0, -1):
        e = text_img(text, fnt, fill=edge + (255,), **kw)
        canvas.alpha_composite(e, (pad + i, pad + i))
    canvas.alpha_composite(fill, (pad, pad))
    streak = Image.new('RGBA', fill.size, (0, 0, 0, 0))
    ImageDraw.Draw(streak).rectangle(
        (0, int(fill.height * 0.14), fill.width, int(fill.height * 0.36)),
        fill=(255, 255, 255, 60))
    streak.putalpha(ImageChops.multiply(streak.split()[-1], fill.split()[-1]))
    canvas.alpha_composite(streak, (pad, pad))
    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def put(canvas, layer, cx=None, cy=None, x=None, y=None, glow=None, glow_r=8, glow_a=0.85):
    if layer is None:
        return
    if cx is not None:
        x = int(cx - layer.width / 2)
    if cy is not None:
        y = int(cy - layer.height / 2)
    x, y = int(x or 0), int(y or 0)
    if glow:
        g = Image.new('RGBA', (layer.width + 4 * glow_r, layer.height + 4 * glow_r), (0, 0, 0, 0))
        alpha = layer.split()[-1]
        mask = Image.new('L', g.size, 0)
        mask.paste(alpha, (2 * glow_r, 2 * glow_r))
        mask = mask.filter(ImageFilter.GaussianBlur(glow_r)).point(
            lambda a: min(255, int(a * glow_a * 1.55)))
        g.paste(Image.new('RGBA', g.size, tuple(glow) + (255,)), (0, 0), mask)
        _paste(canvas, g, x - 2 * glow_r, y - 2 * glow_r)
    _paste(canvas, layer, x, y)


def _paste(canvas, layer, x, y):
    if x < 0 or y < 0:
        layer = layer.crop((max(0, -x), max(0, -y), layer.width, layer.height))
        x, y = max(0, x), max(0, y)
    if layer.width <= 0 or layer.height <= 0:
        return
    if x < canvas.width and y < canvas.height:
        canvas.alpha_composite(layer, (x, y))


def rr_pts(x0, y0, x1, y1, r, n=10):
    r = min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
    pts = []
    for cx, cy, a0, a1 in (
        (x1 - r, y0 + r, -90, 0),
        (x1 - r, y1 - r, 0, 90),
        (x0 + r, y1 - r, 90, 180),
        (x0 + r, y0 + r, 180, 270),
    ):
        for i in range(n + 1):
            a = math.radians(a0 + (a1 - a0) * i / float(n))
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def hex_pts(x0, y0, w, h, cut):
    return [
        (x0 + cut, y0), (x0 + w - cut, y0),
        (x0 + w, y0 + h / 2.0), (x0 + w - cut, y0 + h),
        (x0 + cut, y0 + h), (x0, y0 + h / 2.0),
    ]


def slant_pts(x0, y0, w, h, skew):
    """Italic parallelogram (top edge shifted right)."""
    return [(x0 + skew, y0), (x0 + w, y0), (x0 + w - skew, y0 + h), (x0, y0 + h)]


def poly_mask(size, pts):
    m = Image.new('L', size, 0)
    ImageDraw.Draw(m).polygon([(int(x), int(y)) for x, y in pts], fill=255)
    return m


def bevel_frame(size, pts, gold_hi, gold_lo, width=6):
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).line(
        pts + [pts[0]], fill=mix(gold_lo, (0, 0, 0), 0.35) + (255,),
        width=width + 3, joint='curve')
    ImageDraw.Draw(layer).line(
        pts + [pts[0]], fill=gold_hi + (255,), width=width, joint='curve')
    ImageDraw.Draw(layer).line(
        pts + [pts[0]], fill=mix(gold_hi, (255, 255, 255), 0.35) + (200,),
        width=max(2, width // 3), joint='curve')
    return layer


def panel(canvas, pts, fill=None, edge=None, edge_w=3, glow=None, glow_r=12, glow_a=0.5,
          bevel=False):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    pad = 8 + (int(glow_r * 3) if glow else 0)
    x0, y0 = int(min(xs)) - pad, int(min(ys)) - pad
    x1, y1 = int(max(xs)) + pad, int(max(ys)) + pad
    local = [(p[0] - x0, p[1] - y0) for p in pts]
    layer = Image.new('RGBA', (x1 - x0, y1 - y0), (0, 0, 0, 0))
    mask = poly_mask(layer.size, local)
    if fill is not None:
        if isinstance(fill[0], (list, tuple)) and len(fill) >= 2 and not isinstance(fill[0], int):
            if len(fill) >= 3 and isinstance(fill[2], (int, float)) and fill[2] <= 1.0:
                body = vgrad(layer.size, fill[0], fill[1])
                body.putalpha(ImageChops.multiply(
                    mask, Image.new('L', layer.size, int(fill[2] * 255))))
            elif len(fill) >= 3 and isinstance(fill[2], (list, tuple)):
                body = metal_grad(layer.size, fill[0], fill[1], fill[2])
                body.putalpha(mask)
            else:
                body = vgrad(layer.size, fill[0], fill[1])
                body.putalpha(mask)
            layer.alpha_composite(body)
        else:
            col = Image.new('RGBA', layer.size, tuple(fill[:3]) + (fill[3] if len(fill) > 3 else 255,))
            layer.paste(col, (0, 0), mask)
    if glow:
        gm = mask.filter(ImageFilter.GaussianBlur(glow_r)).point(lambda a: int(a * glow_a))
        g = Image.new('RGBA', layer.size, tuple(glow) + (255,))
        g.putalpha(gm)
        layer = Image.alpha_composite(g, layer)
    if bevel and edge:
        hi, lo = (edge if isinstance(edge[0], (list, tuple)) else (edge, mix(edge, (0, 0, 0), 0.4)))
        layer.alpha_composite(bevel_frame(layer.size, local, hi, lo, edge_w))
    elif edge is not None:
        col = mix(edge[0], edge[1], 0.4) + (255,) if isinstance(edge[0], (list, tuple)) else (
            tuple(edge[:3]) + (edge[3] if len(edge) > 3 else 255,))
        ImageDraw.Draw(layer).line(local + [local[0]], fill=col, width=edge_w, joint='curve')
    _paste(canvas, layer, x0, y0)


def open_image(raw):
    if not raw:
        return None
    try:
        if isinstance(raw, Image.Image):
            return raw.convert('RGBA')
        if isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
        else:
            text = str(raw)
            if text.startswith('data:') and ',' in text:
                data = base64.b64decode(text.split(',', 1)[1])
            else:
                data = base64.b64decode(text)
        return Image.open(BytesIO(data)).convert('RGBA')
    except Exception:
        return None


def face_fit(im, box_w, box_h, face=None):
    if im is None:
        return Image.new('RGB', (box_w, box_h), (18, 28, 48))
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    im = im.convert('RGB')
    iw, ih = im.size
    ratio = box_w / float(box_h)
    if face:
        fx, fy, fw, fh = face
        cx, cy = fx + fw / 2.0, fy + fh / 2.0
        ch = min(float(ih), max(fh / 0.34, ih * 0.42))
        cw = ch * ratio
        if cw > iw:
            cw, ch = float(iw), float(iw) / ratio
        x0, y0 = cx - cw / 2.0, cy - 0.34 * ch
    else:
        if (iw / float(ih)) >= ratio:
            ch, cw = ih * 0.96, ih * 0.96 * ratio
        else:
            cw, ch = iw * 0.96, iw * 0.96 / ratio
        x0, y0 = (iw - cw) / 2.0, ih * 0.05
    x0 = max(0.0, min(x0, iw - cw))
    y0 = max(0.0, min(y0, ih - ch))
    return im.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((box_w, box_h), _RES)


def asset(name, h=None, w=None):
    """Load a reference asset from static/src/img/top5, optionally resized."""
    key = (name, h, w)
    hit = _asset_cache.get(key)
    if hit is not None:
        return hit.copy()
    try:
        im = Image.open(os.path.join(_TOP5, name)).convert('RGBA')
    except Exception:
        return None
    if h or w:
        if h and not w:
            w = max(1, int(im.width * h / float(im.height)))
        elif w and not h:
            h = max(1, int(im.height * w / float(im.width)))
        im = im.resize((int(w), int(h)), _RES)
    _asset_cache[key] = im.copy()
    return im


class Palette(object):
    def __init__(self, ink='#1e5bb8', bright='#f5a623', night=None, key='vanilla'):
        self.key = key or 'vanilla'
        self.ink = hex_rgb(night or ink)
        self.gold = hex_rgb(bright, (245, 166, 35))
        self.gold_hi = mix(self.gold, (255, 255, 255), 0.55)
        self.gold_mid = mix(self.gold, (255, 255, 255), 0.10)
        self.gold_lo = mix(self.gold, (0, 0, 0), 0.38)
        self.navy = mix(self.ink, (2, 6, 16), 0.82)
        self.panel = mix(mix(self.ink, (8, 18, 40), 0.55), (0, 0, 0), 0.30)
        self.panel_hi = mix(self.ink, (4, 10, 26), 0.72)
        self.deep = mix(self.ink, (0, 0, 0), 0.90)
        self.red_hi = (140, 20, 36)
        self.red_lo = (52, 5, 12)


def build_bg(pal):
    try:
        bg = Image.open(_STADIUM).convert('RGB')
    except Exception:
        bg = Image.new('RGB', (W, H), pal.deep)
    bg = ImageOps.fit(bg, (W, H), method=_RES, centering=(0.5, 0.55)).convert('RGBA')
    # Near-black navy night sky on top, stadium/pitch showing through at the bottom.
    wash = Image.new('RGBA', (1, H))
    px = wash.load()
    stops = ((0.00, 246), (0.30, 238), (0.62, 205), (0.80, 150), (1.00, 70))
    sky = mix(pal.ink, (0, 0, 0), 0.90)
    for y in range(H):
        t = y / float(H - 1)
        for i in range(len(stops) - 1):
            if stops[i][0] <= t <= stops[i + 1][0]:
                u = (t - stops[i][0]) / (stops[i + 1][0] - stops[i][0])
                a = int(stops[i][1] + (stops[i + 1][1] - stops[i][1]) * u)
                break
        px[0, y] = sky + (a,)
    bg = Image.alpha_composite(bg, wash.resize((W, H)))
    for cx, cy, r, col, a in (
        (90, 330, 140, (210, 225, 255), 70),
        (990, 330, 140, (210, 225, 255), 70),
        (540, 30, 420, mix(pal.ink, (255, 255, 255), 0.35), 26),
        (880, 150, 200, (255, 190, 90), 34),
    ):
        blob = Image.new('L', (W, H), 0)
        ImageDraw.Draw(blob).ellipse((cx - r, cy - r, cx + r, cy + r), fill=a)
        blob = blob.filter(ImageFilter.GaussianBlur(60))
        tint = Image.new('RGBA', (W, H), col + (255,))
        tint.putalpha(blob)
        bg = Image.alpha_composite(bg, tint)
    return bg


def draw_brand(canvas):
    try:
        brand = Image.open(_BRAND).convert('RGBA')
    except Exception:
        return
    bh = 38
    bw = max(1, int(brand.width * bh / float(brand.height or 1)))
    put(canvas, brand.resize((bw, bh), _RES), cx=W / 2.0, y=14)


def _soft_edges(im, left=0, top=0, right=0, bottom=0):
    """Multiply alpha by a smooth falloff on the given edges (pixel widths)."""
    w, h = im.size
    mask = Image.new('L', (w, h), 255)
    px = mask.load()

    def sm(t):
        t = max(0.0, min(1.0, t))
        return t * t * (3 - 2 * t)

    for y in range(h):
        fy = 1.0
        if top:
            fy = min(fy, sm(y / float(top)))
        if bottom:
            fy = min(fy, sm((h - 1 - y) / float(bottom)))
        for x in range(w):
            f = fy
            if left:
                f = min(f, sm(x / float(left)))
            if right:
                f = min(f, sm((w - 1 - x) / float(right)))
            px[x, y] = int(255 * f)
    a = ImageChops.multiply(im.split()[-1], mask)
    out = im.copy()
    out.putalpha(a)
    return out


def draw_side_props(canvas, pal):
    """Batsman (left) and gavel (right) from the reference art, fully feathered."""
    try:
        bat = Image.open(os.path.join(_TOP5, 'ref_batsman.jpg')).convert('RGBA')
    except Exception:
        bat = None
    if bat is not None:
        bat = bat.resize((int(bat.width * 290 / float(bat.height)), 290), _RES)
        bat = _soft_edges(bat, left=4, top=40, right=70, bottom=90)
        erase = Image.new('L', bat.size, 0)
        ImageDraw.Draw(erase).polygon([(0, 0), (92, 0), (0, 96)], fill=255)
        erase = erase.filter(ImageFilter.GaussianBlur(14))
        bat.putalpha(ImageChops.multiply(bat.split()[-1], ImageChops.invert(erase)))
        put(canvas, bat, x=0, y=44)
    try:
        gav = Image.open(os.path.join(_TOP5, 'ref_gavel.jpg')).convert('RGBA')
    except Exception:
        gav = None
    if gav is not None:
        gav = gav.resize((int(gav.width * 270 / float(gav.height)), 270), _RES)
        gav = _soft_edges(gav, left=80, top=36, right=2, bottom=90)
        put(canvas, gav, x=W - gav.width, y=64)


def draw_title_block(canvas, data, pal):
    eyebrow = (data.get('title_eyebrow') or '').upper()
    title = (data.get('tournament_name') or 'TOURNAMENT').upper()
    ribbon = (data.get('description') or data.get('scope_label') or '').upper()

    # BATTLE OF  (wide-tracked, flanked by hairlines)
    cy = 80
    if eyebrow:
        eb = text_img(eyebrow, font(FONT, 24), fill=(232, 236, 246), spacing=9, shear=0.16)
        put(canvas, eb, cx=W / 2.0, cy=cy)
        for sgn in (-1, 1):
            lx = W / 2.0 + sgn * (eb.width / 2.0 + 18)
            for i in range(70):
                a = int(200 * (1 - i / 70.0))
                xx = int(lx + sgn * i)
                ImageDraw.Draw(canvas).line([(xx, cy), (xx, cy)], fill=(230, 200, 130, a))
    # Title (single line, squeezed so long names still fit)
    max_w = 560
    squeeze = 0.86

    def _title(text, start):
        return chrome_text(text, start, (255, 255, 255), (150, 160, 182),
                           max_w=max_w, minimum=22, spacing=0, shear=0.20,
                           extrude=2, stroke=2, squeeze=squeeze)

    t_img = _title(title, 62)
    tcy = 125
    words = title.split()
    # Long names: wrap to two lines instead of shrinking to unreadable size.
    if len(title) > 22 and len(words) > 1:
        best, diff = None, 10 ** 6
        for i in range(1, len(words)):
            a, b = ' '.join(words[:i]), ' '.join(words[i:])
            if abs(len(a) - len(b)) < diff:
                best, diff = (a, b), abs(len(a) - len(b))
        l1, l2 = _title(best[0], 38), _title(best[1], 38)
        put(canvas, l1, cx=W / 2.0, cy=113, glow=(210, 222, 245), glow_r=5, glow_a=0.2)
        put(canvas, l2, cx=W / 2.0, cy=151, glow=(210, 222, 245), glow_r=5, glow_a=0.2)
        t_w, tcy = max(l1.width, l2.width), 132
    else:
        put(canvas, t_img, cx=W / 2.0, cy=tcy, glow=(210, 222, 245), glow_r=6, glow_a=0.22)
        t_w = t_img.width

    # Laurels hugging the title
    lh = 124
    lau = asset('ref_laurel.png', h=lh)
    if lau is not None:
        lx0 = W / 2.0 - t_w / 2.0 - lau.width + 14
        rx0 = W / 2.0 + t_w / 2.0 - 14
        put(canvas, lau, x=int(lx0), cy=tcy + 2)
        put(canvas, ImageOps.mirror(lau), x=int(rx0), cy=tcy + 2)

    # Gold ribbon
    y = 172
    if ribbon:
        rf = fit_font(FONT, ribbon, 380, 20, 12, 2, 0.95)
        rt = text_img(ribbon, rf, fill=(24, 14, 0, 255), spacing=2, shear=0.14,
                      stroke=0, squeeze=0.95)
        rw = min(760, max(330, rt.width + 110))
        hx = (W - rw) / 2.0
        ry = y
        panel(canvas, hex_pts(hx, ry, rw, 40, 30),
              fill=(pal.gold_hi, mix(pal.gold_hi, pal.gold_lo, 0.45), pal.gold_lo),
              edge=(pal.gold_hi, pal.gold_lo), edge_w=3, bevel=True,
              glow=pal.gold, glow_r=10, glow_a=0.45)
        put(canvas, rt, cx=W / 2.0, cy=ry + 20)
        # flanking hairlines
        d = ImageDraw.Draw(canvas)
        for sgn, x_a in ((-1, hx - 8), (1, hx + rw + 8)):
            for i in range(60):
                a = int(210 * (1 - i / 60.0))
                d.point((int(x_a + sgn * i), int(ry + 20)), fill=pal.gold_hi + (a,))
        return ry + 48
    return y + 10


def draw_top5_plaque(canvas, pal, y0):
    pw, ph = 690, 120
    x0 = (W - pw) / 2.0
    py = y0 + 24
    pts = hex_pts(x0, py, pw, ph, 54)
    panel(canvas, [(p[0] + 4, p[1] + 10) for p in pts],
          fill=((0, 0, 0), (0, 0, 0), 0.55), edge=None)
    panel(canvas, pts,
          fill=(pal.red_hi, mix(pal.red_hi, pal.red_lo, 0.5), pal.red_lo),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=6, bevel=True,
          glow=pal.gold, glow_r=16, glow_a=0.55)
    # inner velvet sheen
    sheen = Image.new('RGBA', (int(pw - 120), 36), (255, 255, 255, 0))
    ImageDraw.Draw(sheen).rectangle((0, 0, sheen.width, 10), fill=(255, 190, 190, 22))
    put(canvas, sheen, cx=W / 2.0, y=py + 10)

    top5 = chrome_text('TOP 5', 86, (255, 255, 255), (178, 188, 206),
                       max_w=330, minimum=44, shear=0.20, extrude=3, stroke=2)
    bids = chrome_text('BIDS', 86, pal.gold_hi, pal.gold_lo,
                       max_w=290, minimum=44, shear=0.20, extrude=3, stroke=2,
                       edge=mix(pal.gold_lo, (0, 0, 0), 0.5))
    gap = 26
    total = top5.width + gap + bids.width
    cy = py + ph / 2.0 + 2
    put(canvas, top5, x=(W - total) / 2.0, cy=cy, glow=(255, 255, 255), glow_r=6, glow_a=0.25)
    put(canvas, bids, x=(W - total) / 2.0 + top5.width + gap, cy=cy,
        glow=pal.gold, glow_r=8, glow_a=0.45)
    crown = asset('ref_crown.png', w=108)
    if crown is not None:
        put(canvas, crown, cx=W / 2.0, y=py - crown.height + 14,
            glow=pal.gold, glow_r=8, glow_a=0.45)
    return py + ph + 18


def team_badge(logo_raw, size=50, radius=8):
    logo = open_image(logo_raw)
    if logo is None:
        return None
    box = Image.new('RGBA', (size, size), (255, 255, 255, 255))
    lg = ImageOps.contain(logo, (size - 8, size - 8), _RES)
    box.alpha_composite(lg, ((size - lg.width) // 2, (size - lg.height) // 2))
    m = Image.new('L', (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    box.putalpha(m)
    return box


def _two_lines(text, max_chars=11):
    if len(text) <= max_chars or ' ' not in text:
        return [text]
    words = text.split()
    best, diff = None, 10 ** 6
    for i in range(1, len(words)):
        a, b = ' '.join(words[:i]), ' '.join(words[i:])
        d = abs(len(a) - len(b))
        if d < diff:
            best, diff = [a, b], d
    return best or [text]


def draw_hero(canvas, card, pal, y0):
    x0, y, w, h = 47, y0, 975, 408
    pts = rr_pts(x0, y, x0 + w, y + h, 26)
    panel(canvas, pts, fill=(pal.panel_hi, pal.deep),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=6, bevel=True,
          glow=pal.gold, glow_r=16, glow_a=0.5)
    # Right half: deep blue sheen
    sheen = Image.new('RGBA', (w - 360, h - 20), (0, 0, 0, 0))
    sm = Image.new('L', sheen.size, 0)
    ImageDraw.Draw(sm).polygon([(60, 0), (sheen.width, 0), (sheen.width, sheen.height), (0, sheen.height)], fill=255)
    sg = vgrad(sheen.size, mix(pal.ink, (0, 0, 0), 0.25), mix(pal.ink, (0, 0, 0), 0.75))
    sg.putalpha(sm.point(lambda a: int(a * 0.55)))
    put(canvas, sg, x=x0 + 340, y=y + 10)

    # Photo (slanted right edge)
    ptop, pbot = y + 10, y + h - 10
    px0, ptr, pbr = x0 + 10, x0 + 408, x0 + 322
    pw, ph = ptr - px0, pbot - ptop
    photo = ImageEnhance.Contrast(face_fit(card.get('photo'), pw, ph, card.get('face'))).enhance(1.08)
    pm = Image.new('L', (pw, ph), 0)
    ImageDraw.Draw(pm).polygon([(0, 0), (pw, 0), (pbr - px0, ph), (0, ph)], fill=255)
    rm = Image.new('L', (pw, ph), 0)
    ImageDraw.Draw(rm).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=22, fill=255)
    pm = ImageChops.multiply(pm, rm)
    pr = photo.convert('RGBA')
    pr.putalpha(pm)
    # warm gold glow behind the photo
    put(canvas, pr, x=px0, y=ptop)
    d = ImageDraw.Draw(canvas)
    for wdt, col in ((7, mix(pal.gold_lo, (0, 0, 0), 0.3)), (5, pal.gold), (2, pal.gold_hi)):
        d.line([(ptr - 1, ptop + 14), (pbr + 1, pbot - 14)], fill=col + (255,), width=wdt)

    # Rank-1 emblem (shield + crown + laurels from reference art)
    cxr = x0 + 548
    emb = asset('ref_rank1.png', h=172)
    if emb is not None:
        put(canvas, emb, cx=cxr, y=y + 20, glow=pal.gold, glow_r=12, glow_a=0.35)
    kx = cxr + emb.width / 2.0 + 6 if emb is not None else cxr + 100
    rk = text_img('RANK ONE', font(FONT, 21), fill=(255, 255, 255), spacing=3, shear=0.16)
    put(canvas, rk, x=kx, y=y + 62)
    buy = text_img('BIGGEST BUY', font(FONT, 21), fill=(26, 16, 0), spacing=2, shear=0.14)
    bw = buy.width + 44
    bpts = slant_pts(kx, y + 94, bw, 40, 12)
    panel(canvas, bpts, fill=(pal.gold_hi, pal.gold_mid, pal.gold_lo),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=2, bevel=True,
          glow=pal.gold, glow_r=8, glow_a=0.4)
    put(canvas, buy, cx=kx + bw / 2.0, cy=y + 114)

    nx = x0 + 400
    name = (card.get('name') or 'PLAYER').upper()
    nl = chrome_text(name, 84, (255, 255, 255), (170, 180, 200),
                     max_w=500, minimum=34, shear=0.20, extrude=2, stroke=2)
    put(canvas, nl, x=nx, y=y + 196, glow=(220, 230, 250), glow_r=6, glow_a=0.2)

    role = (card.get('role') or '').upper()
    if role:
        dot = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
        ImageDraw.Draw(dot).ellipse((0, 0, 15, 15), fill=pal.gold_hi + (255,))
        put(canvas, dot, x=nx + 6, cy=y + 296)
        put(canvas, text_img(role, font(FONT, 20), fill=(222, 228, 242), spacing=2, shear=0.10),
            x=nx + 32, cy=y + 296)

    ty = y + h - 98
    badge = team_badge(card.get('team_logo'), size=82, radius=10)
    tx = nx + 6
    if badge is not None:
        put(canvas, badge, x=tx, y=ty)
        tx += 98
    team = (card.get('team_name') or 'TEAM').upper()
    aw_, ax_ = 300, x0 + w - 300 - 22
    lines = _two_lines(team, 11)
    sz = 26 if len(lines) > 1 else 24
    th = 0
    imgs = []
    for ln in lines:
        im = text_img(ln, fit_font(FONT, ln, max(90, ax_ - 14 - tx), sz, 13, 0), fill=(255, 255, 255), spacing=0, shear=0.08)
        imgs.append(im)
        th += im.height + 4
    yy = ty + 41 - th / 2.0
    for im in imgs:
        put(canvas, im, x=tx, y=int(yy))
        yy += im.height + 4

    amt = (card.get('points_display') or '').upper()
    ax, ay, aw, ah = ax_, y + h - 140, aw_, 108
    apts = slant_pts(ax, ay, aw, ah, 30)
    panel(canvas, apts, fill=(pal.gold_hi, pal.gold_mid, pal.gold_lo),
          edge=(pal.gold_hi, mix(pal.gold_lo, (0, 0, 0), 0.25)), edge_w=4, bevel=True,
          glow=pal.gold, glow_r=14, glow_a=0.55)
    put(canvas, text_img('SOLD FOR', font(FONT, 17), fill=(70, 44, 4), spacing=3, shear=0.14),
        cx=ax + aw / 2.0, y=ay + 12)
    put(canvas, text_img(amt, fit_font(FONT, amt, aw - 80, 50, 24), fill=(18, 10, 0),
                         shear=0.18, stroke=1),
        cx=ax + aw / 2.0, cy=ay + 70)
    return y + h + 18


def _rank_emblem(rank, box_h=80):
    if rank in (2, 3):
        em = asset('ref_rank%d.png' % rank, h=box_h)
        if em is not None:
            return em
    # Slanted steel plaque with italic number (ranks 4+)
    w, h = 76, 62
    pad = 8
    layer = Image.new('RGBA', (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    pts = [(p[0] + pad, p[1] + pad) for p in
           rr_pts(10, 0, w, h, 14)]
    sk = [(x + (h - (y - pad)) * 0.0, y) for x, y in pts]
    panel(layer, sk, fill=((22, 40, 74), (6, 12, 28)),
          edge=((226, 232, 244), (120, 130, 150)), edge_w=3, bevel=True)
    num = chrome_text(str(rank), 40, (255, 255, 255), (186, 196, 214),
                      shear=0.22, extrude=1, stroke=1)
    put(layer, num, cx=layer.width / 2.0 + 2, cy=layer.height / 2.0)
    return layer


def draw_row(canvas, card, pal, y0, rank):
    x0, w, h = 53, 976, 92
    pts = rr_pts(x0, y0, x0 + w, y0 + h, 18)
    panel(canvas, pts, fill=(pal.panel_hi, pal.deep),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=3, bevel=True,
          glow=pal.gold, glow_r=8, glow_a=0.3)
    # soft diagonal sheen on the left
    sh = Image.new('RGBA', (260, h - 10), (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(0, 0), (170, 0), (60, sh.height), (0, sh.height)],
                               fill=(255, 220, 150, 20))
    put(canvas, sh, x=x0 + 6, y=y0 + 5)

    em = _rank_emblem(rank, 82)
    put(canvas, em, cx=x0 + 62, cy=y0 + h / 2.0)

    ph = 76
    px = x0 + 130
    photo = face_fit(card.get('photo'), ph, ph, card.get('face'))
    pmask = Image.new('L', (ph, ph), 0)
    ImageDraw.Draw(pmask).rounded_rectangle((0, 0, ph - 1, ph - 1), radius=12, fill=255)
    pr = photo.convert('RGBA')
    pr.putalpha(pmask)
    ring = Image.new('RGBA', (ph + 8, ph + 8), (0, 0, 0, 0))
    ImageDraw.Draw(ring).rounded_rectangle((0, 0, ph + 7, ph + 7), radius=15,
                                           outline=pal.gold_hi + (255,), width=3)
    put(canvas, ring, x=px - 4, cy=y0 + h / 2.0)
    put(canvas, pr, x=px, cy=y0 + h / 2.0)

    cx = px + ph + 22
    name = (card.get('name') or 'PLAYER').upper()
    put(canvas, text_img(name, fit_font(FONT, name, 226, 28, 14, 0, 0.92), fill=(255, 255, 255),
                         shear=0.12, squeeze=0.92),
        x=cx, y=y0 + 16)
    role = (card.get('role') or '').upper()
    if role:
        dot = Image.new('RGBA', (12, 12), (0, 0, 0, 0))
        ImageDraw.Draw(dot).ellipse((0, 0, 11, 11), fill=pal.gold_hi + (255,))
        put(canvas, dot, x=cx, cy=y0 + 66)
        put(canvas, text_img(role, font(FONT, 14), fill=(210, 218, 232), spacing=1, shear=0.10),
            x=cx + 20, cy=y0 + 66)

    ImageDraw.Draw(canvas).line(
        [(x0 + 468, y0 + 18), (x0 + 468, y0 + h - 18)],
        fill=pal.gold_mid + (210,), width=2)

    tx = x0 + 494
    badge = team_badge(card.get('team_logo'), size=68, radius=9)
    if badge is not None:
        put(canvas, badge, x=tx, cy=y0 + h / 2.0)
        tx += 84
    team = (card.get('team_name') or 'TEAM').upper()
    lines = _two_lines(team, 14)
    imgs = [text_img(ln, fit_font(FONT, ln, 190, 22, 12, 0, 0.94), fill=(255, 255, 255),
                     shear=0.08, squeeze=0.94) for ln in lines]
    th = sum(i.height + 3 for i in imgs)
    yy = y0 + h / 2.0 - th / 2.0
    for im in imgs:
        put(canvas, im, x=tx, y=int(yy))
        yy += im.height + 3

    amt = (card.get('points_display') or '').upper()
    aw, ah = 214, 70
    ax = x0 + w - aw - 14
    ay = y0 + (h - ah) / 2.0
    apts = slant_pts(ax, ay, aw, ah, 14)
    panel(canvas, apts, fill=(pal.gold_hi, pal.gold_mid, pal.gold_lo),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=2, bevel=True,
          glow=pal.gold, glow_r=7, glow_a=0.35)
    put(canvas, text_img('SOLD FOR', font(FONT, 12), fill=(70, 44, 4), spacing=2, shear=0.14),
        cx=ax + aw / 2.0, y=ay + 8)
    put(canvas, text_img(amt, fit_font(FONT, amt, aw - 56, 30, 16), fill=(18, 10, 0), shear=0.16),
        cx=ax + aw / 2.0, cy=ay + 42)
    return y0 + h + 8


def draw_footer(canvas, data, pal):
    edition = (data.get('edition_label') or 'Auction Edition').upper()
    put(canvas, text_img('////  ' + edition, font(FONT, 15),
                         fill=pal.gold_hi, spacing=2, shear=0.14),
        x=34, y=H - 78)
    try:
        brand = Image.open(_BRAND).convert('RGBA')
        bh = 28
        bw = max(1, int(brand.width * bh / float(brand.height or 1)))
        brand = brand.resize((bw, bh), _RES)
    except Exception:
        brand = None
    label = text_img('POWERED BY', font(FONT, 13), fill=pal.gold_hi,
                     spacing=3, shear=0.12)
    inner = label.width + 16 + (brand.width if brand else 0)
    pw = max(420, inner + 90)
    ph = 52
    x0 = (W - pw) / 2.0
    y0 = H - 112
    panel(canvas, hex_pts(x0, y0, pw, ph, 28),
          fill=((8, 10, 18), (2, 4, 10), 0.94),
          edge=(pal.gold_hi, pal.gold_lo), edge_w=3, bevel=True,
          glow=pal.gold, glow_r=12, glow_a=0.45)
    lx = x0 + (pw - inner) / 2.0
    put(canvas, label, x=lx, cy=y0 + ph / 2.0)
    if brand:
        put(canvas, brand, x=lx + label.width + 16, cy=y0 + ph / 2.0)


def render_top_bid_poster(data):
    pal = Palette(
        ink=data.get('ink') or '#1e5bb8',
        bright=data.get('bright') or '#f5a623',
        night=data.get('night_color'),
        key=data.get('key') or 'vanilla',
    )
    canvas = build_bg(pal)
    draw_side_props(canvas, pal)
    draw_brand(canvas)
    y = draw_title_block(canvas, data, pal)
    y = draw_top5_plaque(canvas, pal, y)
    cards = list(data.get('cards') or [])[:5]
    if cards:
        y = draw_hero(canvas, cards[0], pal, y)
        for i, card in enumerate(cards[1:], start=2):
            y = draw_row(canvas, card, pal, y, i)
    draw_footer(canvas, data, pal)
    out = BytesIO()
    canvas.convert('RGB').save(out, format='JPEG', quality=94, optimize=True, dpi=(72, 72))
    return out.getvalue()
