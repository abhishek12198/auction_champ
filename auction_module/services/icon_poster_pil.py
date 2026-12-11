# -*- coding: utf-8 -*-
"""Reserved / Icon Player poster, 1080x1920 (9:16).

The chrome (crimson night, floodlights, gold frame, shield, tier hexagon with
crown and laurels, name plate, gold plates, footer strip) is a generated empty
template, ``static/src/img/icon_poster/bg.jpg``. Everything that carries data
is drawn here with Pillow: logos, titles, player photo, tier, name and team.

The crimson in the template is re-hued to the tier's primary colour (gold
stays gold). Presentation only.
"""
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from . import icon_player_poster as legacy
from . import player_card_pil as pc

W, H = 1080, 1920
_IMG = os.path.join(legacy._MODULE, 'static', 'src', 'img', 'icon_poster')
_RES = Image.LANCZOS

GOLD_HI, GOLD_MID, GOLD_LO = (255, 242, 176), (255, 205, 60), (196, 128, 16)
DEFAULT_PRIMARY = (196, 22, 34)
FNAME = 'Montserrat-Bold.ttf'

# Anchors measured on the template (1080x1920).
HDR_LOGO_BOX = (270, 290)
HDR_LOGO_C = (232, 158)
TITLE_CX = 698
PILL_C = (711, 202)
PILL_TEXT_W = 330
DATE_CX, DATE_CY = 690, 277
HEX_CX = 543
PLATE_C = (535, 1334)
TEAM_LOGO_C = (312, 1584)
TEAM_LOGO_BOX = (262, 300)
TEAM_PLATE_C = (721, 1617)
TEAM_PLATE_W = 380
FOOT_CY = 1828

_bg_cache = {}
_mask_cache = {}


# ── colour helpers ──────────────────────────────────────────────────────────
def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _luma(rgb):
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _primary(hex_color):
    """Tier primary, kept readable on a dark poster. None = reference crimson."""
    raw = (hex_color or '').strip()
    if not raw:
        return None
    rgb = legacy._as_rgb(raw, DEFAULT_PRIMARY)
    if _luma(rgb) > 225:
        rgb = (205, 210, 220)
    elif _luma(rgb) < 40:
        rgb = (86, 92, 104)
    return rgb


def load_bg(primary):
    key = primary or 'default'
    hit = _bg_cache.get(key)
    if hit is not None:
        return hit.copy()
    try:
        base = Image.open(os.path.join(_IMG, 'bg.jpg')).convert('RGB')
        if base.size != (W, H):
            base = base.resize((W, H), _RES)
    except Exception:
        base = Image.new('RGB', (W, H), (14, 4, 6))
    out = base if primary is None else _grade_bg(base, primary)
    out = out.convert('RGBA')
    _bg_cache[key] = out
    return out.copy()


def _grade_bg(im, rgb):
    """Re-hue the crimson of the template to ``rgb``; gold stays gold."""
    import numpy as np
    him = im.convert('HSV')
    hsv = np.frombuffer(him.tobytes(), dtype=np.uint8).reshape((him.height, him.width, 3)).astype(np.float32)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    th, ts, tv = pc._rgb_to_hsv_u8(rgb)
    red = (((h <= 14) | (h >= 238)) & (s > 80)).astype(np.uint8) * 255
    wimg = Image.frombytes('L', (im.width, im.height), red.tobytes()).filter(ImageFilter.GaussianBlur(0.9))
    weight = np.frombuffer(wimg.tobytes(), dtype=np.uint8).reshape((im.height, im.width)).astype(np.float32) / 255.0
    sat_k = max(0.06, min(1.0, ts / 225.0))
    delta = (th - h + 127.5) % 255.0 - 127.5
    h2 = np.mod(h + weight * delta, 255.0)
    s2 = s * (1 - weight) + (s * sat_k) * weight
    v2 = v * (1 + weight * max(-0.15, min(0.30, (tv - 170.0) / 450.0)))
    out = np.clip(np.stack([h2, s2, v2], axis=-1), 0, 255).astype(np.uint8)
    return Image.frombytes('HSV', (im.width, im.height), out.tobytes()).convert('RGB')


def _shield_mask():
    m = _mask_cache.get('shield')
    if m is None:
        try:
            m = Image.open(os.path.join(_IMG, 'shield_mask.png')).convert('L')
        except Exception:
            m = Image.new('L', (W, H), 0)
            ImageDraw.Draw(m).rectangle((216, 548, 829, 995), fill=255)
        _mask_cache['shield'] = m
    return m.copy()


# ── drawing helpers ─────────────────────────────────────────────────────────
def _comp(canvas, layer, x, y):
    x, y = int(x), int(y)
    if x < 0 or y < 0:
        layer = layer.crop((max(0, -x), max(0, -y), layer.width, layer.height))
        x, y = max(0, x), max(0, y)
    if x >= canvas.width or y >= canvas.height or layer.width <= 0 or layer.height <= 0:
        return
    canvas.alpha_composite(layer, (x, y))


def _glow(canvas, mask, x, y, color, radius, strength):
    pad = int(radius * 3)
    g = Image.new('L', (mask.width + 2 * pad, mask.height + 2 * pad), 0)
    g.paste(mask, (pad, pad))
    g = g.filter(ImageFilter.GaussianBlur(radius)).point(lambda a: min(255, int(a * strength)))
    layer = Image.new('RGBA', g.size, tuple(color) + (255,))
    layer.putalpha(g)
    _comp(canvas, layer, x - pad, y - pad)


def _panel(canvas, pts, fill, edge_w=4, glow=None, glow_r=14, glow_a=0.8, sheen=0.0,
           edge_cols=(GOLD_HI, GOLD_LO)):
    """Slanted polygon with gradient fill and gold edge (only for an oversized pill)."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    m = int(edge_w + 4)
    x0, y0 = int(min(xs)) - m, int(min(ys)) - m
    w, h = int(max(xs)) - x0 + m, int(max(ys)) - y0 + m
    ss = 3
    sp = [((x - x0) * ss, (y - y0) * ss) for x, y in pts]
    big = (w * ss, h * ss)
    body = Image.new('L', big, 0)
    ImageDraw.Draw(body).polygon(sp, fill=255)
    ring = Image.new('L', big, 0)
    ImageDraw.Draw(ring).line(sp + [sp[0]], fill=255, width=edge_w * ss, joint='curve')
    layer = Image.new('RGBA', big, (0, 0, 0, 0))
    f = pc.vgrad(big, fill[0], fill[1])
    f.putalpha(body)
    layer.alpha_composite(f)
    if sheen:
        sh = Image.new('RGBA', big, (255, 255, 255, 0))
        sd = ImageDraw.Draw(sh)
        hh = int(big[1] * 0.45)
        for yy in range(hh):
            sd.line([(0, yy), (big[0], yy)], fill=(255, 255, 255, int(255 * sheen * (1 - yy / float(hh)))))
        sh.putalpha(ImageChops.multiply(sh.split()[-1], body))
        layer.alpha_composite(sh)
    e = pc.vgrad(big, edge_cols[0], edge_cols[1])
    e.putalpha(ring)
    layer.alpha_composite(e)
    layer = layer.resize((w, h), _RES)
    if glow:
        _glow(canvas, ring.resize((w, h), _RES), x0, y0, glow, glow_r, glow_a)
    _comp(canvas, layer, x0, y0)


def _text(text, fnt, fill=None, grad=None, spacing=0, shear=0.2, stroke=0,
          stroke_col=(0, 0, 0), pad=40):
    """Italic display text with optional vertical gradient and outline."""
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
    if shear:
        cy = size[1] / 2.0
        mask = mask.transform(size, Image.AFFINE, (1, shear, -shear * cy, 0, 1, 0), resample=Image.BICUBIC)
    outline = mask.filter(ImageFilter.MaxFilter(2 * stroke + 1)) if stroke else None
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    if outline is not None:
        o = Image.new('RGBA', size, tuple(stroke_col) + (255,))
        o.putalpha(outline)
        layer.alpha_composite(o)
    f = pc.vgrad(size, grad[0], grad[1]) if grad else Image.new('RGBA', size, tuple(fill or (255, 255, 255)) + (255,))
    f.putalpha(mask)
    layer.alpha_composite(f)
    bbox = (outline or mask).getbbox()
    return layer.crop(bbox) if bbox else layer


def _fit(text, max_w, start, minimum=20, spacing=0, shear=0.2, fname=FNAME):
    size = start
    while size > minimum:
        f = pc.font(fname, size)
        if f.getlength(text) + spacing * max(0, len(text) - 1) + shear * size * 0.8 <= max_w:
            return f
        size -= 2
    return pc.font(fname, minimum)


def _split_lines(text):
    words = text.split()
    if len(words) < 2:
        return [text]
    best = None
    for i in range(1, len(words)):
        a, b = ' '.join(words[:i]), ' '.join(words[i:])
        score = abs(len(a) - len(b))
        if best is None or score < best[0]:
            best = (score, a, b)
    return [best[1], best[2]]


# ── logos: blend into the poster, no box ────────────────────────────────────
def _blend_logo(im):
    """RGBA logo with a plain backdrop removed so it sits straight on the poster."""
    import numpy as np
    rgba = im.convert('RGBA')
    w, h = rgba.size
    if rgba.split()[-1].getextrema()[0] < 40:      # already has real transparency
        return rgba
    arr = np.frombuffer(rgba.convert('RGB').tobytes(), dtype=np.uint8).reshape((h, w, 3)).astype(np.int32)
    border = np.concatenate([arr[0], arr[-1], arr[:, 0], arr[:, -1]])
    bg = np.median(border, axis=0)
    if (np.abs(border - bg).sum(axis=1) < 60).mean() < 0.80:
        return _feather(rgba)                       # no clean backdrop
    dist = np.abs(arr - bg).sum(axis=2)
    try:
        import cv2
        near = (dist < 70).astype(np.uint8)
        padded = np.pad(near, 1, constant_values=1)
        ff = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
        cv2.floodFill(padded, ff, (0, 0), 2, flags=4)   # only backdrop touching the border
        back = padded[1:-1, 1:-1] == 2
    except Exception:
        return _feather(rgba)
    a = np.where(back, 0, 255).astype(np.uint8)
    soft = Image.frombytes('L', (w, h), a.tobytes())
    soft = soft.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.1))
    out = rgba.copy()
    out.putalpha(soft)
    return out


def _feather(rgba):
    w, h = rgba.size
    m = Image.new('L', (w, h), 0)
    r = max(4, int(min(w, h) * 0.06))
    ImageDraw.Draw(m).rounded_rectangle((r, r, w - r, h - r), radius=r * 2, fill=255)
    m = m.filter(ImageFilter.GaussianBlur(r * 0.7))
    out = rgba.copy()
    out.putalpha(ImageChops.multiply(out.split()[-1], m))
    return out


def _mean_luma(rgba):
    import numpy as np
    sm = rgba.copy()
    sm.thumbnail((96, 96))
    a = np.frombuffer(sm.tobytes(), dtype=np.uint8).reshape((sm.height, sm.width, 4)).astype(np.float32)
    wgt = a[..., 3] / 255.0
    if wgt.sum() < 1:
        return 128.0
    lum = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    return float((lum * wgt).sum() / wgt.sum())


def _place_logo(canvas, raw, box, center):
    """Fit a logo into ``box`` around ``center``; a soft halo lifts it off the dark poster."""
    logo = legacy._open_bytes(raw)
    if logo is None:
        return False
    logo = _blend_logo(logo)
    bb = logo.split()[-1].point(lambda a: 255 if a > 24 else 0).getbbox()
    if bb:
        logo = logo.crop(bb)
    logo = ImageOps.contain(logo, box, _RES)
    dark = _mean_luma(logo) < 105
    pad = 30
    src = Image.new('L', (logo.width + 2 * pad, logo.height + 2 * pad), 0)
    src.paste(logo.split()[-1], (pad, pad))
    if dark:
        halo = src.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(5))
        halo = halo.point(lambda v: min(255, int(v * 0.95)))
        col = (246, 244, 238)
    else:
        halo = src.filter(ImageFilter.GaussianBlur(9)).point(lambda v: min(255, int(v * 0.85)))
        col = (0, 0, 0)
    layer = Image.new('RGBA', src.size, col + (255,))
    layer.putalpha(halo)
    ox, oy = int(center[0] - layer.width / 2), int(center[1] - layer.height / 2)
    _comp(canvas, layer, ox, oy)
    _comp(canvas, logo, ox + pad, oy + pad)
    return True


# ── sections ────────────────────────────────────────────────────────────────
def draw_header(canvas, spec):
    name = (spec.get('tournament_name') or '').strip().upper()
    pill_text = (spec.get('season_line') or '').strip().upper()
    dates = (spec.get('dates_line') or '').strip().upper()
    venue = (spec.get('venue_line') or '').strip().upper()
    _place_logo(canvas, spec.get('tournament_logo'), HDR_LOGO_BOX, HDR_LOGO_C)

    lines = _split_lines(name) if name else []
    if lines:
        fnt = min((_fit(ln, 470, 76, 30, 1, 0.2) for ln in lines), key=lambda f: f.size)
        centers = [100] if len(lines) == 1 else [71, 136]
        for i, ln in enumerate(lines):
            grad = ((255, 255, 255), (204, 212, 230)) if i == 0 else (GOLD_HI, (240, 168, 28))
            t = _text(ln, fnt, grad=grad, spacing=1, shear=0.2, stroke=2, stroke_col=(12, 0, 0))
            pc.put(canvas, t, cx=TITLE_CX + 3, cy=centers[i] + 5, glow=(0, 0, 0), glow_r=5, glow_a=0.5)
            pc.put(canvas, t, cx=TITLE_CX, cy=centers[i])
        lh = 118
        ll, lr = pc._laurel(lh), pc._laurel(lh, mirror=True)
        ly = (centers[0] + centers[-1]) // 2 + 4
        half = min(max(fnt.getlength(ln) for ln in lines) / 2.0 + 6, 250)
        pc.put(canvas, ll, x=int(TITLE_CX - half - 8 - ll.width), cy=ly)
        pc.put(canvas, lr, x=int(TITLE_CX + half + 8), cy=ly)

    if pill_text:
        f = _fit(pill_text, PILL_TEXT_W, 38, 26, 1, 0.16)
        fits = f.getlength(pill_text) + (len(pill_text) - 1) + 0.16 * f.size * 0.8 <= PILL_TEXT_W
        if fits:
            t = _text(pill_text, f, fill=(22, 12, 0), spacing=1, shear=0.18)
        else:
            f = _fit(pill_text, 520, 32, 20, 1, 0.16)
            t = _text(pill_text, f, fill=(22, 12, 0), spacing=1, shear=0.18)
            pw, ph = t.width + 110, 60
            cx, cy = PILL_C
            pts = [(cx - pw / 2 + 22, cy - ph / 2), (cx + pw / 2, cy - ph / 2),
                   (cx + pw / 2 - 22, cy + ph / 2), (cx - pw / 2, cy + ph / 2)]
            _panel(canvas, pts, fill=((255, 232, 122), (226, 156, 22)), edge_w=3,
                   glow=GOLD_MID, glow_r=10, glow_a=0.45, sheen=0.5,
                   edge_cols=((255, 250, 210), (255, 214, 90)))
        pc.put(canvas, t, cx=PILL_C[0], cy=PILL_C[1] + 1)

    segs = []
    if dates:
        segs.append(('\uf073', dates))
    if venue:
        segs.append((pc.FA['location'], venue))
    if segs:
        size = 26
        while True:
            rf = pc.font('Montserrat-SemiBold.ttf', size)
            tot = sum(pc._fa(size).getlength(g) + 10 + rf.getlength(t) for g, t in segs) \
                + (34 if len(segs) > 1 else 0)
            if tot <= 700 or size <= 14:
                break
            size -= 1
        built = []
        for glyph, label in segs:
            ic = pc.text_layer(glyph, pc._fa(rf.size), (255, 255, 255, 255))
            tx = pc.text_layer(label, rf, (245, 247, 252, 255))
            built.append((ic, tx))
        total = sum(ic.width + 10 + tx.width for ic, tx in built) + (34 if len(built) > 1 else 0)
        x = int(DATE_CX - total / 2)
        for i, (ic, tx) in enumerate(built):
            pc.put(canvas, ic, x=x, cy=DATE_CY)
            x += ic.width + 10
            pc.put(canvas, tx, x=x, cy=DATE_CY)
            x += tx.width
            if i < len(built) - 1:
                ImageDraw.Draw(canvas, 'RGBA').line([(x + 17, DATE_CY - 15), (x + 17, DATE_CY + 15)],
                                                     fill=(255, 255, 255, 170), width=2)
                x += 34


# ── hero: enlarged shield frame filled with the player photo ────────────────
HEX_TOP = 1016


def _shield_polygon():
    """Large shield: shallow arched top, straight sides, tapering into the tier hexagon."""
    pts = []
    x0, x1, apex, rim, sides_to = 92, 988, 392, 548, 905
    n = 40
    for i in range(n + 1):                      # quadratic arch from left corner to right corner
        t = i / float(n)
        x = x0 + (x1 - x0) * t
        y = (1 - t) ** 2 * rim + 2 * (1 - t) * t * (apex - (rim - apex)) + t ** 2 * rim
        pts.append((x, y))
    pts += [(x1, sides_to), (755, HEX_TOP), (331, HEX_TOP), (x0, sides_to)]
    return pts


def _poly_mask(pts, ss=3):
    m = Image.new('L', (W * ss, H * ss), 0)
    ImageDraw.Draw(m).polygon([(x * ss, y * ss) for x, y in pts], fill=255)
    return m.resize((W, H), _RES)


def _shield_frame(canvas, pts):
    ss = 2
    big = (W * ss, H * ss)
    sp = [(x * ss, y * ss) for x, y in pts]
    ring = Image.new('L', big, 0)
    ImageDraw.Draw(ring).line(sp + [sp[0]], fill=255, width=13 * ss, joint='curve')
    ring = ring.resize((W, H), _RES)
    _glow(canvas, ring, 0, 0, (255, 176, 30), 22, 0.95)
    _glow(canvas, ring, 0, 0, (255, 226, 120), 6, 0.6)
    gold = pc.vgrad((W, H), (255, 236, 150), (214, 140, 22))
    gold.putalpha(ring)
    canvas.alpha_composite(gold)
    inner = Image.new('L', big, 0)
    cx, cy = W / 2.0, 800.0
    ip = [((cx + (x - cx) * 0.985) * ss, (cy + (y - cy) * 0.97) * ss) for x, y in pts]
    ImageDraw.Draw(inner).line(ip + [ip[0]], fill=210, width=2 * ss, joint='curve')
    inner = inner.resize((W, H), _RES)
    hi = Image.new('RGBA', (W, H), (255, 244, 190, 255))
    hi.putalpha(inner)
    canvas.alpha_composite(hi)


def _face_crop(im, face, bw, bh):
    """Face-led crop that fills the frame as much as the photo allows."""
    iw, ih = im.size
    ratio = bw / float(bh)
    if not face:
        return pc._hero_crop(im, face, bw, bh)
    fx, fy, fw, fh = face
    cx, cy = fx + fw / 2.0, fy + fh / 2.0
    ch = fh / 0.40
    cw = ch * ratio
    if cw > iw:
        cw = float(iw)
        ch = cw / ratio
    if ch > ih:
        ch = float(ih)
        cw = ch * ratio
    x0 = cx - cw / 2.0
    y0 = cy - 0.36 * ch
    x0 = max(0.0, min(x0, iw - cw))
    y0 = max(0.0, min(y0, ih - ch))
    return im.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch)))


def _restore_crown(canvas, keep):
    """Put the template's crown back in front of the player."""
    import numpy as np
    box = (430, 920, 660, 1030)
    crop = keep.crop(box).convert('RGB')
    arr = np.frombuffer(crop.tobytes(), np.uint8).reshape((crop.height, crop.width, 3)).astype(np.int32)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    gold = ((r > 150) & (g > 90) & (r - b > 50)).astype(np.uint8) * 255
    gm = Image.frombytes('L', crop.size, gold.tobytes()).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.5))
    piece = keep.crop(box)
    piece.putalpha(gm)
    canvas.alpha_composite(piece, (box[0], box[1]))


def draw_hero(canvas, spec, primary):
    photo = None
    try:
        photo, _cut = legacy._prepare_player(spec.get('player_photo'))
    except Exception:
        photo = None
    pts = _shield_polygon()
    mask = _poly_mask(pts)
    keep = canvas.copy()
    if photo is not None:
        face = legacy._find_face(spec, photo.convert('RGB'))
        x0, y0, x1, y1 = (int(v) for v in mask.point(lambda v: 255 if v > 40 else 0).getbbox())
        bw, bh = x1 - x0, y1 - y0
        base = photo
        if photo.mode == 'RGBA':      # cut-out: stand the player on a tier-coloured wash
            bgc = Image.new('RGBA', photo.size, tuple(_mix(primary, (0, 0, 0), 0.45)) + (255,))
            bgc.alpha_composite(photo)
            base = bgc
        base = base.convert('RGB')
        crop = _face_crop(base, face, bw, bh).resize((bw, bh), _RES)
        crop = crop.filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=2))
        crop = ImageEnhance.Color(crop).enhance(1.05)
        # darken the corners and the bottom so it sits in the poster
        wash = Image.new('RGB', (bw, bh), _mix(primary, (0, 0, 0), 0.62))
        vign = Image.new('L', (bw, bh), 0)
        ImageDraw.Draw(vign).ellipse((-bw * 0.12, -bh * 0.18, bw * 1.12, bh * 1.04), fill=255)
        vign = ImageOps.invert(vign.filter(ImageFilter.GaussianBlur(70))).point(lambda v: int(v * 0.5))
        crop = Image.composite(wash, crop, vign)
        col = Image.new('L', (1, bh), 0)
        cp = col.load()
        f0 = 940 - y0
        for yy in range(bh):
            if yy > f0:
                cp[0, yy] = min(255, int(150 * min(1.0, (yy - f0) / float(HEX_TOP - 940))))
        fade = col.resize((bw, bh))
        crop = Image.composite(Image.new('RGB', (bw, bh), _mix(primary, (0, 0, 0), 0.78)), crop, fade)
        layer = crop.convert('RGBA')
        layer.putalpha(mask.crop((x0, y0, x1, y1)))
        canvas.alpha_composite(layer, (x0, y0))
    _shield_frame(canvas, pts)
    _restore_crown(canvas, keep)


def draw_tier(canvas, spec):
    label = (spec.get('badge_label') or 'RESERVED').strip().upper()
    words = label.split()
    first, rest = words[0], ' '.join(words[1:])
    cx = HEX_CX
    if rest:
        f1 = _fit(first, 360, 98, 40, 3, 0.18)
        t1 = _text(first, f1, grad=(GOLD_HI, (238, 160, 24)), spacing=3, shear=0.18, stroke=3,
                   stroke_col=(70, 36, 0))
        pc.put(canvas, t1, cx=cx, cy=1096, glow=(255, 170, 20), glow_r=9, glow_a=0.35)
        f2 = _fit(rest, 300, 46, 22, 4, 0.18)
        t2 = _text(rest, f2, grad=((250, 252, 255), (170, 178, 196)), spacing=4, shear=0.18, stroke=2,
                   stroke_col=(20, 20, 26))
        pc.put(canvas, t2, cx=cx, cy=1164)
        star_y = 1208
    else:
        f1 = _fit(first, 360, 112, 40, 3, 0.18)
        t1 = _text(first, f1, grad=(GOLD_HI, (238, 160, 24)), spacing=3, shear=0.18, stroke=3,
                   stroke_col=(70, 36, 0))
        pc.put(canvas, t1, cx=cx, cy=1120, glow=(255, 170, 20), glow_r=9, glow_a=0.35)
        star_y = 1198
    stars = pc.text_layer('\uf005 \uf005 \uf005 \uf005 \uf005', pc._fa(22), (255, 205, 60, 255), spacing=6)
    pc.put(canvas, stars, cx=cx, cy=star_y)


def draw_name(canvas, spec):
    name = (spec.get('player_name') or '').strip().upper()
    if not name:
        return
    f = _fit(name, 780, 134, 40, 2, 0.2)
    t = _text(name, f, grad=((255, 255, 255), (196, 204, 222)), spacing=2, shear=0.2, stroke=2,
              stroke_col=(34, 0, 4))
    pc.put(canvas, t, cx=PLATE_C[0] + 6, cy=PLATE_C[1] + 8, glow=(0, 0, 0), glow_r=7, glow_a=0.6)
    pc.put(canvas, t, cx=PLATE_C[0] + 1, cy=PLATE_C[1] + 2)


def draw_team(canvas, spec):
    _place_logo(canvas, spec.get('team_logo'), TEAM_LOGO_BOX, TEAM_LOGO_C)
    team = (spec.get('team_name') or '').strip().upper()
    if not team:
        return
    words = team.split()
    lead, last = (' '.join(words[:-1]), words[-1]) if len(words) > 1 else ('', words[0])
    cx, cy = TEAM_PLATE_C
    if lead:
        f = _fit(lead, 400, 98, 34, 2, 0.2)
        t = _text(lead, f, grad=((255, 255, 255), (200, 208, 226)), spacing=2, shear=0.2, stroke=2,
                  stroke_col=(20, 0, 4))
        lx = cx if t.width > 300 else cx - 100     # short lead words sit left, like the reference
        pc.put(canvas, t, cx=lx + 3, cy=1527 + 5, glow=(0, 0, 0), glow_r=5, glow_a=0.5)
        pc.put(canvas, t, cx=lx, cy=1527)
    f2 = _fit(last, TEAM_PLATE_W - 40, 88, 28, 2, 0.2)
    t2 = _text(last, f2, fill=(24, 12, 0), spacing=2, shear=0.2)
    pc.put(canvas, t2, cx=cx, cy=cy + 2)


def draw_footer(canvas):
    lab = pc.text_layer('POWERED BY', pc.font('Montserrat-SemiBold.ttf', 22), (240, 240, 244, 255), spacing=4)
    brand = pc._brand_logo()
    if brand:
        bh = 46
        bw = max(1, int(brand.width * bh / float(brand.height or 1)))
        brand = brand.resize((bw, bh), _RES)
        total = lab.width + 28 + brand.width
        x = int((W - total) / 2)
        pc.put(canvas, lab, x=x, cy=FOOT_CY)
        pc.put(canvas, brand, x=x + lab.width + 28, cy=FOOT_CY)
    else:
        pc.put(canvas, lab, cx=W / 2 - 120, cy=FOOT_CY)
        t = pc.text_layer('AUCTIONCHAMP', pc.font(FNAME, 30), (255, 255, 255, 255), spacing=3)
        pc.put(canvas, t, cx=W / 2 + 150, cy=FOOT_CY)


def render(spec):
    """Return JPEG bytes (1080x1920)."""
    primary_hex = _primary(spec.get('tier_color'))
    primary = primary_hex or DEFAULT_PRIMARY
    canvas = load_bg(primary_hex)
    draw_hero(canvas, spec, primary)
    draw_header(canvas, spec)
    draw_tier(canvas, spec)
    draw_name(canvas, spec)
    draw_team(canvas, spec)
    draw_footer(canvas)
    out = BytesIO()
    canvas.convert('RGB').save(out, format='JPEG', quality=94, optimize=True, subsampling=0, dpi=(144, 144))
    return out.getvalue()
