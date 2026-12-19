# -*- coding: utf-8 -*-
"""9:16 (1080x1920) premium player-card compositor.

Pure presentation helper: it receives the already-computed card ``values``
(see ``auction.team.player._card_values``) and the player's photo and paints
them over the generated chrome shells in ``static/src/img/player_card``.

All three statuses share one geometry (the registered shell); sold / unsold
shells are colour grades of it, so only palette, badge and auction panels
change between statuses.
"""
import base64
import math
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1920

_MOD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT_DIR = os.path.join(_MOD, 'static', 'src', 'assets', 'fonts')
_IMG_DIR = os.path.join(_MOD, 'static', 'src', 'img', 'player_card')

# ── Geometry (1080x1920 px; measured on the generated shell) ────────────────
PHOTO_BOX = (74, 318, 1006, 992)
PHOTO_FADE = (868, 986)                     # alpha 1 -> 0 over this y range
NAME_CY = 1066
ROLE_CY = 1169
ROLE_MAX_W = 520
TOP_ROW = (84, 1247, 998, 1434)
TOP_DIVIDERS = (294, 544, 782)              # baked dividers for a 4-up row
BOTTOM_ROW = [(84, 1462, 529, 1644), (555, 1462, 998, 1644)]
BADGE_CENTER = (274, 948)

PALETTES = {
    'registered': {
        'accent': (255, 201, 40), 'accent_hi': (255, 229, 138),
        'label': (201, 217, 245), 'value': (255, 255, 255),
        'icon': (255, 201, 40), 'divider': (92, 168, 255, 120),
    },
    'sold': {
        'accent': (255, 199, 44), 'accent_hi': (255, 230, 154),
        'label': (214, 196, 232), 'value': (255, 255, 255),
        'icon': (255, 199, 44), 'divider': (255, 199, 44, 110),
    },
    'unsold': {
        'accent': (174, 182, 191), 'accent_hi': (227, 231, 235),
        'label': (174, 182, 191), 'value': (255, 255, 255),
        'icon': (227, 231, 235), 'divider': (174, 182, 191, 110),
    },
}

# FontAwesome 4.7 glyphs
FA = {
    'age': '\uf073', 'location': '\uf041', 'id': '\uf2c2', 'xp': '\uf017',
    'style': '\uf0e7', 'category': '\uf080', 'coins': '\uf1c0', 'jersey': '\uf007',
    'height': '\uf07d', 'team': '\uf0c0', 'check': '\uf00c', 'gavel': '\uf0e3',
    'ban': '\uf05e', 'foot': '\uf1e3', 'kabaddi': '\uf0c0', 'bolt': '\uf0e7',
    'trophy': '\uf091', 'shield': '\uf132', 'star': '\uf005', 'ball': '\uf111',
    'hand': '\uf256', 'user': '\uf007',
}
_LABEL_ICON = (
    ('tier', 'shield'), ('auction status', 'trophy'), ('batting', 'bolt'), ('bowling', 'ball'), ('position', 'location'),
    ('role', 'user'), ('weight', 'height'),
    ('age', 'age'), ('location', 'location'), ('player id', 'id'),
    ('experience', 'xp'), ('playing style', 'style'), ('style', 'style'),
    ('category', 'category'), ('base points', 'coins'), ('points', 'coins'),
    ('height', 'height'), ('club', 'team'), ('jersey', 'jersey'),
    ('number', 'jersey'), ('foot', 'foot'), ('hand', 'style'),
)

_font_cache = {}


def font(fname, size):
    key = (fname, size)
    f = _font_cache.get(key)
    if f is None:
        try:
            f = ImageFont.truetype(os.path.join(_FONT_DIR, fname), size)
        except Exception:
            f = ImageFont.load_default()
        _font_cache[key] = f
    return f


def _text_width(fnt, text):
    """Width of ``text`` for FreeType and bitmap fallback fonts."""
    if not text:
        return 0
    try:
        return float(fnt.getlength(text))
    except Exception:
        pass
    try:
        bbox = fnt.getbbox(text)
        return float(bbox[2] - bbox[0]) if bbox else 0.0
    except Exception:
        pass
    try:
        return float(fnt.getsize(text)[0])
    except Exception:
        return float(len(text) * getattr(fnt, 'size', 10))


def _fa(size):
    return font('fontawesome-webfont.ttf', size)


def _has_glyph(fnt, ch):
    try:
        return bool(fnt.getmask(ch).getbbox())
    except Exception:
        return False


def _amount_font(text):
    """Pick a display font that can paint every unit symbol in the amount."""
    for fname in ('Teko-ExtraBold.ttf', 'Oswald-Bold.ttf', 'Rajdhani-Bold.ttf'):
        fnt = font(fname, 60)
        missing = False
        for ch in text or '':
            if ch.isspace() or ch.isalnum() or ch in ',.-':
                continue
            if not _has_glyph(fnt, ch):
                missing = True
                break
        if not missing:
            return fname
    return 'Oswald-Bold.ttf'


def vgrad(size, top, bottom):
    w, h = size
    col = Image.new('RGBA', (1, h))
    px = col.load()
    for y in range(h):
        t = y / float(max(1, h - 1))
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    return col.resize((w, h))


def text_layer(text, fnt, fill, spacing=0, shear=0.0, pad=36):
    """Render text to a tight RGBA layer; optional letter-spacing + italic shear."""
    text = text or ''
    if spacing:
        widths = [_text_width(fnt, c) for c in text]
        tw = int(sum(widths) + spacing * max(0, len(text) - 1))
    else:
        tw = int(_text_width(fnt, text))
    try:
        asc, desc = fnt.getmetrics()
    except Exception:
        size = int(getattr(fnt, 'size', 10) or 10)
        asc, desc = size, max(2, size // 4)
    layer = Image.new('RGBA', (max(1, tw) + 2 * pad, asc + desc + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if spacing:
        x = pad
        for ch, w in zip(text, widths):
            d.text((x, pad), ch, font=fnt, fill=fill)
            x += w + spacing
    else:
        d.text((pad, pad), text, font=fnt, fill=fill)
    if shear:
        cy = layer.height / 2.0
        layer = layer.transform(
            layer.size, Image.AFFINE, (1, shear, -shear * cy, 0, 1, 0),
            resample=Image.BICUBIC)
    bbox = layer.getbbox()
    return layer.crop(bbox) if bbox else layer


def fit_font(fname, text, max_w, start, minimum=24, spacing=0):
    size = start
    while size > minimum:
        f = font(fname, size)
        w = _text_width(f, text) + spacing * max(0, len(text) - 1)
        if w <= max_w:
            return f
        size -= 2
    return font(fname, minimum)


def put(canvas, layer, cx=None, cy=None, x=None, y=None, glow=None, glow_r=8, glow_a=0.9):
    if cx is not None:
        x = int(cx - layer.width / 2)
    if cy is not None:
        y = int(cy - layer.height / 2)
    if glow:
        g = Image.new('RGBA', (layer.width + 4 * glow_r, layer.height + 4 * glow_r), (0, 0, 0, 0))
        alpha = layer.split()[-1]
        mask = Image.new('L', g.size, 0)
        mask.paste(alpha, (2 * glow_r, 2 * glow_r))
        mask = mask.filter(ImageFilter.GaussianBlur(glow_r))
        mask = mask.point(lambda a: min(255, int(a * glow_a * 1.6)))
        g.paste(Image.new('RGBA', g.size, tuple(glow) + (255,)), (0, 0), mask)
        canvas.alpha_composite(g, (max(0, x - 2 * glow_r), max(0, y - 2 * glow_r)))
    canvas.alpha_composite(layer, (max(0, x), max(0, y)))


def gradient_text(text, fname, size, top, bottom, spacing=0, shear=0.0, max_w=None, minimum=24):
    fnt = fit_font(fname, text, max_w, size, minimum, spacing) if max_w else font(fname, size)
    mask = text_layer(text, fnt, (255, 255, 255, 255), spacing, shear)
    fill = vgrad(mask.size, top, bottom)
    fill.putalpha(mask.split()[-1])
    return fill


def _decode_uri(uri):
    if not uri or ',' not in uri:
        return None
    try:
        return Image.open(BytesIO(base64.b64decode(uri.split(',', 1)[1]))).convert('RGBA')
    except Exception:
        return None


def load_shell(status_key):
    name = 'shell_%s_bg.jpg' % (status_key if status_key in PALETTES else 'registered')
    try:
        im = Image.open(os.path.join(_IMG_DIR, name)).convert('RGB')
        if im.size != (W, H):
            im = im.resize((W, H), Image.LANCZOS)
        return im.convert('RGBA')
    except Exception:
        return Image.new('RGBA', (W, H), (6, 22, 51, 255))


def _parse_hex(color):
    if not color:
        return None
    c = str(color).strip().lstrip('#')
    if len(c) == 3:
        c = ''.join(ch * 2 for ch in c)
    if len(c) != 6:
        return None
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return None


def _rgb_to_hsv_u8(rgb):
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
    s = 0.0 if mx == 0 else d / mx
    return h * 255.0, s * 255.0, mx * 255.0


def _palette_for_tier(hex_color):
    """Registered-only UI palette derived from the tier primary color."""
    rgb = _parse_hex(hex_color) or (52, 152, 219)
    # avoid near-white / near-black accents
    if sum(rgb) > 700:
        rgb = (52, 152, 219)
    if sum(rgb) < 90:
        rgb = (52, 73, 94)
    r, g, b = rgb
    hi = tuple(min(255, int(c + (255 - c) * 0.45)) for c in rgb)
    mid = tuple(min(255, int(c * 0.85 + 40)) for c in rgb)
    return {
        'accent': (255, 201, 40), 'accent_hi': (255, 229, 138),
        'label': tuple(min(255, int(c * 0.55 + 140)) for c in rgb),
        'value': (255, 255, 255),
        'icon': hi,
        'divider': mid + (130,),
        'glow': rgb,
        'photo_tint': tuple(max(0, int(c * 0.22)) for c in rgb),
        'tier_rgb': rgb,
        'tier_hi': hi,
    }


_shell_tier_cache = {}


def grade_registered_shell(base_rgba, hex_color):
    """Retint the royal-blue registered chrome toward the tier primary color.

    Gold frame / role plate and the baked REGISTERED badge are left alone so
    the premium metals stay intact. Sold / unsold never call this.
    """
    rgb = _parse_hex(hex_color)
    if not rgb:
        return base_rgba
    # default shell is already the Blue tier look
    if rgb == (52, 152, 219):
        return base_rgba
    key = '#%02x%02x%02x' % rgb
    hit = _shell_tier_cache.get(key)
    if hit is not None:
        return hit.copy()

    import numpy as np
    rgb_im = base_rgba.convert('RGB')
    arr = np.frombuffer(rgb_im.tobytes(), dtype=np.uint8).reshape(
        (rgb_im.height, rgb_im.width, 3)).copy()
    hsv_im = Image.fromarray(arr, 'RGB').convert('HSV')
    hsv = np.frombuffer(hsv_im.tobytes(), dtype=np.uint8).reshape(
        (hsv_im.height, hsv_im.width, 3)).astype(np.float32).copy()
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    th, ts, tv = _rgb_to_hsv_u8(rgb)

    # Cool blues / cyans that make up the stadium wash + glass tiles.
    blue = (h >= 115) & (h <= 200) & (s > 28) & (v > 18)
    # Soft cyan neon beams
    neon = (h >= 100) & (h <= 210) & (s > 80) & (v > 140)

    if sum(rgb) < 140:  # dark / gray tiers -> charcoal wash
        s[blue] = s[blue] * 0.22
        v[blue] = v[blue] * 0.85
        h[blue] = th
    elif rgb == (255, 255, 255) or sum(rgb) > 700:
        s[blue] = s[blue] * 0.18
        v[blue] = np.clip(v[blue] * 1.05, 0, 255)
    else:
        # Pull hue toward the tier, keep relative saturation shape.
        h[blue] = th
        # Match tier saturation loosely without blowing out dark areas
        target_s = max(90.0, min(230.0, ts * 1.05))
        s[blue] = np.clip(s[blue] * 0.35 + target_s * 0.65, 0, 255)
        # Slight value lift for bright tiers (yellow/green), darken for deep reds
        boost = 1.0 + (tv - 160.0) / 700.0
        v[blue] = np.clip(v[blue] * boost, 0, 255)
        h[neon] = th
        s[neon] = np.clip(s[neon] * 0.5 + target_s * 0.5, 0, 255)

    out = Image.fromarray(np.clip(hsv, 0, 255).astype(np.uint8), 'HSV').convert('RGBA')
    _shell_tier_cache[key] = out
    return out.copy()


# ── Header ───────────────────────────────────────────────────────────────────
def _brand_logo():
    try:
        return Image.open(os.path.join(_IMG_DIR, 'brand_logo_white.png')).convert('RGBA')
    except Exception:
        return None


def _fit_wrapped(text, fname, max_w, start, minimum, max_lines=2, spacing=1):
    """Return (font, lines) fitting text into max_w across up to max_lines."""
    text = (text or '').strip()
    if not text:
        return font(fname, minimum), []
    size = start
    while size >= minimum:
        f = font(fname, size)
        if _text_width(f, text) + spacing * max(0, len(text) - 1) <= max_w:
            return f, [text]
        words = text.split()
        if len(words) < 2 or max_lines < 2:
            size -= 2
            continue
        # greedy wrap into max_lines
        lines, cur = [], ''
        for w in words:
            trial = (cur + ' ' + w).strip()
            if _text_width(f, trial) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
                if len(lines) >= max_lines:
                    break
        if cur and len(lines) < max_lines:
            lines.append(cur)
        if len(lines) <= max_lines and all(_text_width(f, ln) <= max_w for ln in lines):
            # if leftover words remain, shrink
            used = ' '.join(lines)
            if used == text or size <= minimum:
                return f, lines
        size -= 2
    f = font(fname, minimum)
    if _text_width(f, text) <= max_w:
        return f, [text]
    # hard truncate last resort
    out = text
    while out and _text_width(f, out + '…') > max_w:
        out = out[:-1]
    return f, [(out + '…') if out else text[:1]]


_laurel_cache = {}


def _laurel(h=122, mirror=False):
    """Procedural gold laurel branch (opens to the right; mirror for the other side)."""
    key = (int(h), bool(mirror))
    hit = _laurel_cache.get(key)
    if hit is not None:
        return hit.copy()
    ss = 4
    w = int(h * 0.50)
    W2, H2 = w * ss, h * ss
    mask = Image.new('L', (W2, H2), 0)
    d = ImageDraw.Draw(mask)
    p0, p1, p2 = (0.72 * W2, 0.97 * H2), (-0.20 * W2, 0.50 * H2), (0.84 * W2, 0.03 * H2)

    def bez(t):
        u = 1 - t
        return (u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1])

    def tang(t):
        u = 1 - t
        dx = 2 * u * (p1[0] - p0[0]) + 2 * t * (p2[0] - p1[0])
        dy = 2 * u * (p1[1] - p0[1]) + 2 * t * (p2[1] - p1[1])
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n

    d.line([bez(i / 40.0) for i in range(41)], fill=255, width=int(2.6 * ss))

    def leaf(cx, cy, ang, length, width):
        pts = []
        steps = 14
        for i in range(steps + 1):
            t = i / float(steps)
            ww = math.sin(math.pi * t) ** 0.8 * width / 2.0
            pts.append((t * length, ww))
        for i in range(steps, -1, -1):
            t = i / float(steps)
            ww = math.sin(math.pi * t) ** 0.8 * width / 2.0
            pts.append((t * length, -ww))
        ca, sa = math.cos(ang), math.sin(ang)
        d.polygon([(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in pts], fill=255)

    n = 8
    for i in range(n):
        t = 0.10 + 0.82 * i / float(n - 1)
        cx, cy = bez(t)
        tx, ty = tang(t)
        base = math.atan2(ty, tx)
        length = H2 * (0.215 - 0.06 * t)
        width = length * 0.42
        for off in (-0.80, 0.80):
            leaf(cx, cy, base + off, length, width)
    cx, cy = bez(1.0)
    tx, ty = tang(1.0)
    leaf(cx, cy, math.atan2(ty, tx), H2 * 0.16, H2 * 0.065)

    fill = vgrad((W2, H2), (255, 238, 160), (196, 132, 18))
    fill.putalpha(mask)
    edge = mask.filter(ImageFilter.MaxFilter(3))
    shade = Image.new('RGBA', (W2, H2), (110, 66, 0, 255))
    shade.putalpha(ImageChops.subtract(edge, mask).point(lambda v: min(255, v * 2)))
    out = Image.new('RGBA', (W2, H2), (0, 0, 0, 0))
    out.alpha_composite(shade)
    out.alpha_composite(fill)
    out = out.resize((w, h), Image.LANCZOS)
    out = ImageOps.mirror(out) if mirror else out
    _laurel_cache[key] = out
    return out.copy()


def _logo_badge(logo, side):
    """Gold-edged rounded badge holding the tournament logo."""
    ss = 3
    S = side * ss
    src = logo.convert('RGBA')
    badge = Image.new('RGBA', (S, S), (10, 14, 30, 255))
    inner_box = int(S * 0.94)
    fitted = ImageOps.contain(src, (inner_box, inner_box), Image.LANCZOS)
    badge.alpha_composite(fitted, ((S - fitted.width) // 2, (S - fitted.height) // 2))
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=22 * ss, fill=255)
    pad = 6 * ss
    out = Image.new('RGBA', (S + 2 * pad, S + 2 * pad), (0, 0, 0, 0))
    ring = vgrad(out.size, (255, 236, 150), (200, 138, 20))
    rm = Image.new('L', out.size, 0)
    ImageDraw.Draw(rm).rounded_rectangle(
        (0, 0, out.width - 1, out.height - 1), radius=26 * ss, fill=255)
    ring.putalpha(rm)
    out.alpha_composite(ring)
    inner = Image.new('RGBA', out.size, (0, 0, 0, 0))
    inner.paste(badge, (pad, pad), mask)
    out.alpha_composite(inner)
    return out.resize((out.width // ss, out.height // ss), Image.LANCZOS)


def _balanced_name_lines(text, max_w, start=42, minimum=22):
    """Silver headline: one line if short, else two balanced lines, shrunk to fit."""
    fname = 'Oswald-Bold.ttf'
    words = text.split()
    size = start
    while size >= minimum:
        f = font(fname, size)
        lengths = lambda s_: _text_width(f, s_) + 1 * max(0, len(s_) - 1)
        if len(words) < 2 or (lengths(text) <= max_w * 0.60):
            if lengths(text) <= max_w:
                return f, [text]
        best = None
        for i in range(1, len(words)):
            a_, b_ = ' '.join(words[:i]), ' '.join(words[i:])
            m = max(lengths(a_), lengths(b_))
            if best is None or m < best[0]:
                best = (m, a_, b_)
        if best and best[0] <= max_w:
            return f, [best[1], best[2]]
        size -= 2
    f = font(fname, minimum)
    if len(words) >= 2:
        i = max(1, len(words) // 2)
        return f, [' '.join(words[:i]), ' '.join(words[i:])]
    return f, [text]


def _season_pill(text, max_w):
    fnt = fit_font('Oswald-Bold.ttf', text, max_w - 70, 28, 16, 1)
    t = text_layer(text, fnt, (28, 16, 0, 255), spacing=1, shear=0.16)
    w, h = t.width + 74, max(36, t.height + 14)
    ss = 3
    plate = vgrad((w * ss, h * ss), (255, 232, 130), (212, 146, 18))
    m = Image.new('L', plate.size, 0)
    sk = 16 * ss
    ImageDraw.Draw(m).polygon([(sk, 0), (w * ss, 0), (w * ss - sk, h * ss), (0, h * ss)], fill=255)
    plate.putalpha(m)
    dd = ImageDraw.Draw(plate)
    dd.line([(sk + 6 * ss, 3 * ss), (w * ss - 4 * ss, 3 * ss)], fill=(255, 255, 255, 150), width=2 * ss)
    plate = plate.resize((w, h), Image.LANCZOS)
    plate.alpha_composite(t, (int((w - t.width) / 2), int((h - t.height) / 2)))
    return plate


def draw_header(canvas, values, pal):
    """Tournament header: logo badge + laurels | divider | name, season pill, venue."""
    name = (values.get('tournament_name') or '').strip().upper()
    desc = (values.get('tournament_description') or '').strip().upper()
    venue = (values.get('tournament_venue') or '').strip().upper()
    logo = _decode_uri(values.get('tournament_logo_uri'))
    if not (name or desc or venue or logo):
        return

    LOGO, LAUREL_H = 128, 118
    badge = _logo_badge(logo, LOGO) if logo else None
    laurel_l = _laurel(LAUREL_H) if badge else None
    laurel_r = _laurel(LAUREL_H, mirror=True) if badge else None
    g_l, g_ld, g_dt, g_tr = 2, 24, 24, 12
    fixed = 0
    if badge:
        fixed = (laurel_l.width * 2 + badge.width + 2 + g_l + g_ld + g_dt + g_tr)
    text_max = 1030 - fixed

    # headline (silver gradient, italic, soft shadow)
    name_layers, shadow_layers = [], []
    if name:
        nf, lines = _balanced_name_lines(name, text_max)
        for ln in lines:
            mask = text_layer(ln, nf, (255, 255, 255, 255), spacing=1, shear=0.16)
            fill = vgrad(mask.size, (255, 255, 255), (198, 206, 226))
            fill.putalpha(mask.split()[-1])
            name_layers.append(fill)
            shadow_layers.append(text_layer(ln, nf, (0, 0, 0, 255), spacing=1, shear=0.16))
    pill = _season_pill(desc, min(text_max, 520)) if desc else None
    venue_layer = None
    if venue:
        vf = fit_font('Rajdhani-Bold.ttf', venue, text_max - 40, 22, 14, 1)
        vt = text_layer(venue, vf, (240, 244, 252, 255), spacing=1)
        pin = text_layer(FA['location'], _fa(24), (255, 204, 48, 255))
        venue_layer = Image.new('RGBA', (pin.width + 10 + vt.width, max(pin.height, vt.height)), (0, 0, 0, 0))
        venue_layer.alpha_composite(pin, (0, (venue_layer.height - pin.height) // 2))
        venue_layer.alpha_composite(vt, (pin.width + 10, (venue_layer.height - vt.height) // 2))

    gap_a, gap_b = 5, 7
    heights = [t.height for t in name_layers]
    block_h = sum(heights) + gap_a * max(0, len(heights) - 1)
    if pill:
        block_h += (gap_b if heights else 0) + pill.height
    if venue_layer:
        block_h += (gap_b if (heights or pill) else 0) + venue_layer.height
    text_w = max([t.width for t in name_layers] +
                 ([pill.width] if pill else []) +
                 ([venue_layer.width] if venue_layer else []) + [0])

    total = fixed + text_w
    x0 = int((W - total) / 2)
    cy = max(84, int(block_h / 2.0) + 14)
    if badge:
        put(canvas, laurel_l, x=x0, cy=cy)
        bx = x0 + laurel_l.width + g_l
        put(canvas, badge, x=bx, cy=cy, glow=(pal.get('glow') or (255, 190, 40)), glow_r=9, glow_a=0.30)
        dx = bx + badge.width + g_ld
        # divider
        div = Image.new('RGBA', (3, 112), (0, 0, 0, 0))
        for yy in range(div.height):
            a = int(210 * math.sin(math.pi * yy / float(div.height - 1)) ** 0.8)
            for xx in range(3):
                div.putpixel((xx, yy), (232, 238, 250, a if xx == 1 else a // 3))
        put(canvas, div, x=dx, cy=cy)
        tx0 = dx + 2 + g_dt
    else:
        tx0 = x0
    cx_text = tx0 + text_w / 2.0
    y = cy - block_h / 2.0
    for t, sh in zip(name_layers, shadow_layers):
        put(canvas, sh, cx=cx_text + 2, y=int(y) + 3, glow=(0, 0, 0), glow_r=4, glow_a=0.55)
        put(canvas, t, cx=cx_text, y=int(y))
        y += t.height + gap_a
    if heights:
        y += gap_b - gap_a
    if pill:
        put(canvas, pill, cx=cx_text, y=int(y), glow=(255, 190, 40), glow_r=6, glow_a=0.25)
        y += pill.height + gap_b
    if venue_layer:
        put(canvas, venue_layer, cx=cx_text, y=int(y))
    if badge:
        put(canvas, laurel_r, x=int(tx0 + text_w + g_tr), cy=cy)


def draw_footer_powered(canvas, pal):
    """Small Powered by + AuctionChamp wordmark in the footer arc area."""
    brand = _brand_logo()
    label = text_layer(
        'POWERED BY',
        font('Rajdhani-Bold.ttf', 20),
        (200, 210, 225, 220),
        spacing=2)
    if brand:
        bh = 28
        bw = max(1, int(brand.width * bh / float(brand.height or 1)))
        brand = brand.resize((bw, bh), Image.LANCZOS)
        gap = 14
        total = label.width + gap + brand.width
        x0 = int((W - total) / 2)
        cy = 1868
        put(canvas, label, x=x0, cy=cy)
        put(canvas, brand, x=x0 + label.width + gap, cy=cy,
            glow=(pal.get('glow') or (60, 140, 255)), glow_r=4, glow_a=0.25)
    else:
        put(canvas, label, cx=W / 2 - 80, cy=1868)
        t = text_layer('AuctionChamp', font('Oswald-Bold.ttf', 26), (255, 255, 255, 230), spacing=1)
        put(canvas, t, cx=W / 2 + 70, cy=1868)


def draw_sport_plate(canvas, values, status_key):
    """Baked plate says CRICKET; repaint it for any other sport."""
    sport = (values.get('sport') or 'cricket').lower()
    if sport == 'cricket':
        return
    label = (values.get('sport_label') or sport).upper()
    top, bottom = ((255, 214, 90), (214, 150, 24))
    ink = (14, 18, 30, 255)
    if status_key == 'unsold':
        top, bottom, ink = (232, 235, 238), (156, 162, 170), (20, 22, 26, 255)
    layer = Image.new('RGBA', (W, 140), (0, 0, 0, 0))
    plate = vgrad((470, 118), top, bottom)
    mask = Image.new('L', plate.size, 0)
    ImageDraw.Draw(mask).polygon([(34, 0), (470, 0), (436, 118), (0, 118)], fill=255)
    plate.putalpha(mask)
    # soft edge highlight
    hl = ImageDraw.Draw(plate)
    hl.line([(34, 3), (466, 3)], fill=(255, 255, 255, 150), width=2)
    canvas.alpha_composite(plate, (606, 166))
    glyph = FA['foot'] if sport == 'football' else (FA['kabaddi'] if sport == 'kabaddi' else FA['bolt'])
    fnt = fit_font('Oswald-Bold.ttf', label, 270, 56, 30, 1)
    t = text_layer(label, fnt, ink, spacing=1, shear=0.12)
    ic = text_layer(glyph, _fa(58), ink)
    total = ic.width + 18 + t.width
    x0 = 606 + 235 - total / 2
    put(canvas, ic, x=int(x0), cy=225)
    put(canvas, t, x=int(x0 + ic.width + 18), cy=225)


# ── Hero photo ───────────────────────────────────────────────────────────────
def _hero_crop(im, face, box_w, box_h):
    iw, ih = im.size
    ratio = box_w / float(box_h)
    if face:
        fx, fy, fw, fh = face
        cx, cy = fx + fw / 2.0, fy + fh / 2.0
        ch = min(float(ih), max(fh / 0.34, ih * 0.30))
        cw = ch * ratio
        if cw > iw:
            cw = float(iw)
            ch = cw / ratio
        x0 = cx - cw / 2.0
        y0 = cy - 0.42 * ch
    else:
        cw = float(iw)
        ch = cw / ratio
        if ch > ih:
            ch = float(ih)
            cw = ch * ratio
        x0 = (iw - cw) / 2.0
        y0 = ih * 0.06
    x0 = max(0.0, min(x0, iw - cw))
    y0 = max(0.0, min(y0, ih - ch))
    return im.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch)))


def _photo_alpha_mask(w, h):
    """Chamfered-top window mask with soft bottom fade and side feather."""
    mask = Image.new('L', (w, h), 0)
    ch = 44
    ImageDraw.Draw(mask).polygon(
        [(0, ch), (ch, 0), (w - ch, 0), (w, ch), (w, h), (0, h)], fill=255)
    fy0, fy1 = PHOTO_FADE[0] - PHOTO_BOX[1], PHOTO_FADE[1] - PHOTO_BOX[1]
    ramp = Image.new('L', (1, h), 255)
    rp = ramp.load()
    for y in range(h):
        if y >= fy1:
            rp[0, y] = 0
        elif y > fy0:
            t = (y - fy0) / float(fy1 - fy0)
            rp[0, y] = int(255 * (1 - t) ** 1.6)
    ramp = ramp.resize((w, h))
    mask = ImageChops.multiply(mask, ramp)
    # soft left/right feather
    side = Image.new('L', (w, 1), 255)
    sp = side.load()
    f = 14
    for x in range(w):
        e = min(x, w - 1 - x)
        if e < f:
            sp[x, 0] = int(255 * e / float(f))
    side = side.resize((w, h))
    return ImageChops.multiply(mask, side)


def draw_photo(canvas, photo_im, face, status_key, pal=None):
    x0, y0, x1, y1 = PHOTO_BOX
    bw, bh = x1 - x0, y1 - y0
    if photo_im is None:
        return
    im = ImageOps.exif_transpose(photo_im)
    if max(im.size) > 2400:
        s = 2400.0 / max(im.size)
        im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)

    cutout = False
    if im.mode in ('RGBA', 'LA'):
        a = im.convert('RGBA').split()[-1]
        hist = a.histogram()
        transparent = sum(hist[:20]) / float(sum(hist) or 1)
        cutout = transparent > 0.18
    if cutout:
        im = im.convert('RGBA')
        bb = im.split()[-1].getbbox()
        if bb:
            im = im.crop(bb)
        scale = min((bw * 0.96) / float(im.width), (bh * 1.02) / float(im.height))
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        if status_key == 'unsold':
            g = ImageOps.grayscale(im.convert('RGB')).convert('RGBA')
            g.putalpha(im.split()[-1])
            im = g
        layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        px = int(W / 2 - im.width / 2)
        py = y1 - im.height + 10
        # rim light behind the cutout
        rim = Image.new('RGBA', im.size, (0, 0, 0, 0))
        rc = ((pal or {}).get('tier_hi') or (90, 170, 255)) if status_key == 'registered' else (
            (255, 205, 70) if status_key == 'sold' else (200, 206, 214))
        a = im.split()[-1].filter(ImageFilter.GaussianBlur(14)).point(lambda v: int(v * 0.8))
        rim.paste(Image.new('RGBA', im.size, rc + (255,)), (0, 0), a)
        layer.alpha_composite(rim, (px, py))
        layer.alpha_composite(im, (px, py))
        fade = _photo_alpha_mask(bw, bh)
        full = Image.new('L', (W, H), 0)
        full.paste(fade, (x0, y0))
        alpha = ImageChops.multiply(layer.split()[-1], full)
        layer.putalpha(alpha)
        canvas.alpha_composite(layer)
        return

    im = im.convert('RGB')
    crop = _hero_crop(im, face, bw, bh).resize((bw, bh), Image.LANCZOS)
    crop = crop.filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=2))
    if status_key == 'unsold':
        crop = ImageOps.grayscale(crop).convert('RGB')
        crop = ImageEnhance.Contrast(crop).enhance(1.12)
        crop = ImageEnhance.Brightness(crop).enhance(0.92)
    else:
        crop = ImageEnhance.Contrast(crop).enhance(1.07)
        crop = ImageEnhance.Color(crop).enhance(1.06)
    # blend with the stadium: darken edges, tint toward the shell palette
    tint = (pal or {}).get('photo_tint') if status_key == 'registered' else None
    if not tint:
        tint = {'registered': (8, 30, 80), 'sold': (30, 10, 46), 'unsold': (16, 18, 22)}[status_key]
    vign = Image.new('L', (bw, bh), 0)
    vd = ImageDraw.Draw(vign)
    vd.ellipse((-bw * 0.18, -bh * 0.12, bw * 1.18, bh * 1.05), fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(70))
    inv = ImageOps.invert(vign).point(lambda v: int(v * 0.55))
    crop = Image.composite(Image.new('RGB', (bw, bh), tint), crop, inv)
    layer = crop.convert('RGBA')
    layer.putalpha(_photo_alpha_mask(bw, bh))
    canvas.alpha_composite(layer, (x0, y0))


# ── Badges ───────────────────────────────────────────────────────────────────
def _badge(canvas, text, glyph, top, bottom, border, ink, glow, ring):
    ss = 3
    bw, bh = 360, 112
    w, h = bw * ss, bh * ss
    layer = Image.new('RGBA', (w + 140 * ss // 3, h + 140 * ss // 3), (0, 0, 0, 0))
    ox, oy = 70 * ss // 3, 70 * ss // 3
    body = vgrad((w, h), top, bottom)
    mask = Image.new('L', (w, h), 0)
    c = 26 * ss
    ImageDraw.Draw(mask).polygon(
        [(c, 0), (w - c, 0), (w, c), (w, h - c), (w - c, h), (c, h), (0, h - c), (0, c)], fill=255)
    body.putalpha(mask)
    # glow
    g = Image.new('RGBA', layer.size, (0, 0, 0, 0))
    gm = Image.new('L', layer.size, 0)
    gm.paste(mask, (ox, oy))
    gm = gm.filter(ImageFilter.GaussianBlur(14 * ss))
    g.paste(Image.new('RGBA', layer.size, glow + (255,)), (0, 0), gm.point(lambda a: int(a * 0.85)))
    layer.alpha_composite(g)
    layer.alpha_composite(body, (ox, oy))
    d = ImageDraw.Draw(layer)
    d.polygon(
        [(ox + c, oy), (ox + w - c, oy), (ox + w, oy + c), (ox + w, oy + h - c),
         (ox + w - c, oy + h), (ox + c, oy + h), (ox, oy + h - c), (ox, oy + c)],
        outline=border + (255,), width=5 * ss)
    # glossy top highlight
    hi = Image.new('RGBA', (w - 12 * ss, h // 2 - 4 * ss), (255, 255, 255, 0))
    hd = ImageDraw.Draw(hi)
    for yy in range(hi.height):
        a = int(70 * (1 - yy / float(hi.height)))
        hd.line([(0, yy), (hi.width, yy)], fill=(255, 255, 255, a))
    layer.alpha_composite(hi, (ox + 6 * ss, oy + 5 * ss))
    layer = layer.resize((layer.width // ss, layer.height // ss), Image.LANCZOS)

    # icon ring + glyph
    d = ImageDraw.Draw(layer)
    bx, by = layer.width // 2 - bw // 2, layer.height // 2 - bh // 2
    rcx, rcy, rr = bx + 58, by + bh // 2, 34
    d.ellipse((rcx - rr, rcy - rr, rcx + rr, rcy + rr), fill=ring + (255,))
    gl = text_layer(glyph, _fa(38), tuple(top) + (255,))
    layer.alpha_composite(gl, (int(rcx - gl.width / 2), int(rcy - gl.height / 2)))
    fnt = fit_font('Teko-ExtraBold.ttf', text, bw - 150, 84, 40, 2)
    tl = text_layer(text, fnt, ink + (255,), spacing=2, shear=0.14)
    layer.alpha_composite(tl, (int(bx + 108 + (bw - 150 - tl.width) / 2), int(rcy - tl.height / 2)))

    layer = layer.rotate(2.6, resample=Image.BICUBIC, expand=True)
    canvas.alpha_composite(
        layer, (int(BADGE_CENTER[0] - layer.width / 2), int(BADGE_CENTER[1] - layer.height / 2)))


def draw_status_badge(canvas, status_key):
    if status_key == 'sold':
        _badge(canvas, 'SOLD', FA['gavel'], (66, 214, 104), (16, 128, 52), (176, 255, 196),
               (255, 255, 255), (40, 200, 90), (6, 70, 26))
    elif status_key == 'unsold':
        _badge(canvas, 'UNSOLD', FA['ban'], (236, 52, 66), (150, 10, 24), (255, 150, 156),
               (255, 255, 255), (227, 38, 54), (96, 8, 16))


def draw_nameplate(canvas, status_key):
    """Graded shells lost the baked nameplate corner to inpainting; redraw it."""
    if status_key == 'registered':
        return
    sold = status_key == 'sold'
    top, bottom = ((26, 12, 40), (10, 5, 16)) if sold else ((34, 36, 40), (14, 15, 17))
    edge = (255, 199, 44) if sold else (200, 206, 214)
    pts = [(140, 1012), (992, 998), (970, 1124), (114, 1124)]
    ss = 2
    layer = Image.new('RGBA', (W, 200), (0, 0, 0, 0))
    off = 960
    big = Image.new('RGBA', (W * ss, 200 * ss), (0, 0, 0, 0))
    body = vgrad((W * ss, 200 * ss), top, bottom)
    m = Image.new('L', (W * ss, 200 * ss), 0)
    sp = [(x * ss, (y - off) * ss) for x, y in pts]
    ImageDraw.Draw(m).polygon(sp, fill=255)
    body.putalpha(m)
    glow = Image.new('RGBA', big.size, (0, 0, 0, 0))
    gm = Image.new('L', big.size, 0)
    ImageDraw.Draw(gm).line(sp + [sp[0]], fill=255, width=7 * ss)
    gm = gm.filter(ImageFilter.GaussianBlur(9 * ss))
    glow.paste(Image.new('RGBA', big.size, edge + (255,)), (0, 0), gm.point(lambda a: int(a * 0.55)))
    big.alpha_composite(glow)
    big.alpha_composite(body)
    ImageDraw.Draw(big).line(sp + [sp[0]], fill=edge + (255,), width=3 * ss, joint='curve')
    layer = big.resize((W, 200), Image.LANCZOS)
    canvas.alpha_composite(layer, (0, off))


def draw_name_role(canvas, values, status_key, pal):
    name = (values.get('display_name') or 'PLAYER').upper()
    fnt = fit_font('Teko-ExtraBold.ttf', name, 780, 168, 56, 3)
    top, bottom = (255, 255, 255), (206, 224, 255)
    mask = text_layer(name, fnt, (255, 255, 255, 255), spacing=3, shear=0.13)
    fill = vgrad(mask.size, top, bottom)
    fill.putalpha(mask.split()[-1])
    shadow = text_layer(name, fnt, (0, 0, 0, 255), spacing=3, shear=0.13)
    put(canvas, shadow, cx=W / 2 + 4, cy=NAME_CY + 5, glow=(0, 0, 0), glow_r=6, glow_a=0.7)
    put(canvas, fill, cx=W / 2, cy=NAME_CY, glow=pal['accent'], glow_r=5, glow_a=0.12)

    role = (values.get('role_label') or '').upper()
    sub = (values.get('role_sub') or '').upper()
    txt = role if not sub else '%s  |  %s' % (role, sub)
    if txt.strip():
        f2 = fit_font('Oswald-Bold.ttf', txt, ROLE_MAX_W, 42, 24, 1)
        ink = (14, 18, 30, 255) if status_key != 'unsold' else (18, 20, 24, 255)
        t = text_layer(txt, f2, ink, spacing=1, shear=0.10)
        put(canvas, t, cx=W / 2 + 4, cy=ROLE_CY)


# ── Tiles ────────────────────────────────────────────────────────────────────
def _icon_for(cell):
    lab = (cell.get('label') or '').lower()
    for key, ic in _LABEL_ICON:
        if key in lab:
            return FA[ic]
    return FA['category']


def _stretch_bg(canvas, shell_rgba, box, sample_x):
    x0, y0, x1, y1 = box
    col = shell_rgba.crop((sample_x, y0, sample_x + 1, y1)).resize((x1 - x0, y1 - y0))
    canvas.paste(col, (x0, y0))


def _fit_value(text, max_w, start, fname='Oswald-Bold.ttf', minimum=22):
    return fit_font(fname, text, max_w, start, minimum, 0)


def dedupe_cells(cells, role_sub=''):
    """Drop empty cells and any whose value repeats the role banner or another tile."""
    seen = {(role_sub or '').strip().lower()}
    out = []
    for c in cells or []:
        v = (c.get('value') or '').strip()
        if not v or v.lower() in seen:
            continue
        seen.add(v.lower())
        out.append(c)
    return out


def _value_layer(val, max_w, color, start=50, fname='Oswald-Bold.ttf'):
    """Single line when it fits, otherwise a balanced two-line wrap."""
    f = fit_font(fname, val, max_w, start, 34, 0)
    if _text_width(f, val) <= max_w:
        return text_layer(val, f, color)
    words = val.replace('(', ' (').split()
    if len(words) >= 2:
        best = None
        for i in range(1, len(words)):
            a_, b_ = ' '.join(words[:i]), ' '.join(words[i:])
            score = max(len(a_), len(b_))
            if best is None or score < best[0]:
                best = (score, a_, b_)
        _, a_, b_ = best
        longest = a_ if len(a_) >= len(b_) else b_
        f2 = fit_font(fname, longest, max_w, 36, 20, 0)
        la, lb = text_layer(a_, f2, color), text_layer(b_, f2, color)
        out = Image.new('RGBA', (max(la.width, lb.width), la.height + lb.height + 6), (0, 0, 0, 0))
        out.alpha_composite(la, ((out.width - la.width) // 2, 0))
        out.alpha_composite(lb, ((out.width - lb.width) // 2, la.height + 6))
        return out
    return text_layer(val, fit_font(fname, val, max_w, 34, 18, 0), color)


def _draw_compact(canvas, cells, edges, y0, pal):
    """Icon / label / value tiles between the given x edges (n+1 values)."""
    for i, cell in enumerate(cells):
        cx = (edges[i] + edges[i + 1]) / 2.0
        cw = edges[i + 1] - edges[i] - 26
        ic = text_layer(_icon_for(cell), _fa(40), pal['icon'] + (255,))
        put(canvas, ic, cx=cx, cy=y0 + 40, glow=pal['icon'], glow_r=6, glow_a=0.25)
        ltxt = (cell.get('label') or '').upper()
        lab = text_layer(ltxt, fit_font('Rajdhani-Bold.ttf', ltxt, cw + 8, 25, 17, 1),
                         pal['label'] + (255,), spacing=1)
        put(canvas, lab, cx=cx, cy=y0 + 90)
        if cell.get('gold'):
            color = (255, 214, 90, 255)
        else:
            color = pal['value'] + (255,)
        vl = _value_layer(cell.get('value') or '', cw, color)
        put(canvas, vl, cx=cx, cy=y0 + 140)


def draw_top_row(canvas, shell, cells, pal):
    cells = [c for c in cells if c.get('value')][:4]
    n = len(cells)
    x0, y0, x1, y1 = TOP_ROW
    if n == 0:
        _stretch_bg(canvas, shell, (x0 + 14, y0 + 6, x1 - 14, y1 - 6), 420)
        return
    if n == 4:
        edges = [x0] + list(TOP_DIVIDERS) + [x1]
    else:
        _stretch_bg(canvas, shell, (x0 + 18, y0 + 3, x1 - 18, y1 - 3), 420)
        step = (x1 - x0) / float(n)
        edges = [int(x0 + i * step) for i in range(n)] + [x1]
        d = ImageDraw.Draw(canvas, 'RGBA')
        for e in edges[1:-1]:
            d.line([(e, y0 + 6), (e, y1 - 6)], fill=pal['divider'], width=2)
    _draw_compact(canvas, cells, edges, y0, pal)


def _draw_large(canvas, boxes, cells, pal):
    for box, cell in zip(boxes, cells):
        x0, y0, x1, y1 = box
        icon = text_layer(_icon_for(cell), _fa(78), pal['icon'] + (255,))
        put(canvas, icon, x=x0 + 34, cy=(y0 + y1) / 2.0, glow=pal['icon'], glow_r=8, glow_a=0.3)
        tx = x0 + 34 + 78 + 26
        lab = text_layer((cell.get('label') or '').upper(), font('Rajdhani-Bold.ttf', 30),
                         pal['label'] + (255,), spacing=1)
        put(canvas, lab, x=tx, y=y0 + 30)
        val = cell.get('value') or ''
        gold = bool(cell.get('gold'))
        color_top, color_bot = ((255, 232, 140), (255, 190, 40)) if gold else ((255, 255, 255), (208, 222, 245))
        fnt = fit_font('Teko-ExtraBold.ttf', val, x1 - tx - 22, 108, 44, 2)
        mask = text_layer(val, fnt, (255, 255, 255, 255), spacing=2, shear=0.10)
        fill = vgrad(mask.size, color_top, color_bot)
        fill.putalpha(mask.split()[-1])
        put(canvas, fill, x=tx, y=y0 + 76, glow=(255, 190, 40) if gold else None, glow_r=7, glow_a=0.25)


def draw_bottom_row(canvas, shell, cells, pal):
    cells = [c for c in cells if c.get('value')][:4]
    n = len(cells)
    (lx0, ly0, lx1, ly1), (rx0, ry0, rx1, ry1) = BOTTOM_ROW
    if n == 0:
        _stretch_bg(canvas, shell, (lx0 + 4, ly0 + 2, rx1 - 4, ly1 - 2), 300)
        return
    short = all(len(c.get('value') or '') <= (11 if n == 2 else 17) for c in cells)
    if n == 2 and short:
        _draw_large(canvas, BOTTOM_ROW, cells, pal)
        return
    # single wide tile, or 2-4 compact tiles with a redrawn glass panel
    _stretch_bg(canvas, shell, (lx0 + 4, ly0 + 2, rx1 - 4, ly1 - 2), 300)
    box = (lx0 + 6, ly0 + 4, rx1 - 6, ly1 - 4)
    d = ImageDraw.Draw(canvas, 'RGBA')
    d.rounded_rectangle(box, radius=16, fill=(6, 14, 34, 120), outline=pal['divider'], width=2)
    if n == 1:
        _draw_large(canvas, [box], cells, pal)
        return
    step = (box[2] - box[0]) / float(n)
    edges = [int(box[0] + i * step) for i in range(n)] + [box[2]]
    for e in edges[1:-1]:
        d.line([(e, box[1] + 14), (e, box[3] - 14)], fill=pal['divider'], width=2)
    _draw_compact(canvas, cells, edges, ly0 - 2, pal)


# ── Sold: price panel + winning team ─────────────────────────────────────────
def draw_sold_panels(canvas, shell, values, pal):
    # clear the standard bottom tiles
    _stretch_bg(canvas, shell, (86, 1452, 996, 1742), 300)
    ss = 2
    pw, ph = 900, 172
    px0, py0 = 90, 1458
    pts = [(46, 0), (pw - 46, 0), (pw, 46), (pw, ph - 46), (pw - 46, ph), (46, ph), (0, ph - 46), (0, 46)]
    big = Image.new('RGBA', ((pw + 80) * ss, (ph + 80) * ss), (0, 0, 0, 0))
    sp = [((x + 40) * ss, (y + 40) * ss) for x, y in pts]
    body = vgrad(big.size, (14, 9, 18), (4, 3, 6))
    m = Image.new('L', big.size, 0)
    ImageDraw.Draw(m).polygon(sp, fill=255)
    body.putalpha(m)
    gm = Image.new('L', big.size, 0)
    ImageDraw.Draw(gm).line(sp + [sp[0]], fill=255, width=9 * ss)
    gm = gm.filter(ImageFilter.GaussianBlur(10 * ss))
    glow = Image.new('RGBA', big.size, (0, 0, 0, 0))
    glow.paste(Image.new('RGBA', big.size, (255, 190, 40, 255)), (0, 0), gm.point(lambda a: int(a * 0.8)))
    big.alpha_composite(glow)
    big.alpha_composite(body)
    ImageDraw.Draw(big).line(sp + [sp[0]], fill=(255, 214, 90, 255), width=5 * ss, joint='curve')
    ImageDraw.Draw(big).line(
        [((x + 40) * ss, (y + 40) * ss) for x, y in
         [(58, 9), (pw - 58, 9), (pw - 8, 52)]], fill=(255, 245, 190, 140), width=2 * ss)
    panel = big.resize((big.width // ss, big.height // ss), Image.LANCZOS)
    canvas.alpha_composite(panel, (px0 - 40, py0 - 40))

    # SOLD FOR plate
    plate = vgrad((280, 56), (255, 226, 110), (214, 150, 22))
    pm = Image.new('L', plate.size, 0)
    ImageDraw.Draw(pm).polygon([(22, 0), (280, 0), (258, 56), (0, 56)], fill=255)
    plate.putalpha(pm)
    canvas.alpha_composite(plate, (W // 2 - 140, py0 - 20))
    lab = text_layer('SOLD FOR', font('Oswald-Bold.ttf', 36), (10, 8, 6, 255), spacing=2, shear=0.12)
    put(canvas, lab, cx=W / 2, cy=py0 + 8)

    amt = values.get('sold_amount_display') or ''
    if amt:
        fname = _amount_font(amt)
        t = gradient_text(amt, fname, 150, (255, 238, 160), (255, 184, 24),
                          spacing=3, shear=0.10, max_w=760, minimum=60)
        put(canvas, t, cx=W / 2, cy=py0 + 100, glow=(255, 170, 20), glow_r=9, glow_a=0.35)

    # winning team strip
    sx0, sy0, sw, sh = 98, 1646, 884, 74
    strip = Image.new('RGBA', (sw + 40, sh + 40), (0, 0, 0, 0))
    body = vgrad((sw, sh), (88, 30, 132), (40, 12, 66))
    m = Image.new('L', (sw, sh), 0)
    ImageDraw.Draw(m).polygon([(26, 0), (sw, 0), (sw - 26, sh), (0, sh)], fill=255)
    body.putalpha(m)
    strip.alpha_composite(body, (20, 20))
    ImageDraw.Draw(strip).line(
        [(46, 20), (sw + 20, 20), (sw - 6, sh + 20), (20, sh + 20), (46, 20)],
        fill=(255, 205, 70, 255), width=3)
    canvas.alpha_composite(strip, (sx0 - 20, sy0 - 20))
    wt = text_layer('WINNING TEAM', font('Oswald-Bold.ttf', 30), (255, 226, 130, 255), spacing=2, shear=0.12)
    put(canvas, wt, x=sx0 + 46, cy=sy0 + sh / 2.0)
    crest = _decode_uri(values.get('team_logo_uri'))
    cx_team = sx0 + 46 + wt.width + 44
    if crest:
        ch = 62
        cw = max(1, int(crest.width * ch / float(crest.height or 1)))
        crest = crest.resize((min(cw, 120), ch), Image.LANCZOS)
        put(canvas, crest, x=int(cx_team), cy=sy0 + sh / 2.0, glow=(255, 205, 70), glow_r=5, glow_a=0.3)
        cx_team += crest.width + 30
    team = (values.get('team_name') or '').upper()
    if team:
        tf = fit_font('Teko-ExtraBold.ttf', team, sx0 + sw - 40 - cx_team, 68, 34, 2)
        tl = text_layer(team, tf, (255, 255, 255, 255), spacing=2, shear=0.12)
        put(canvas, tl, x=int(cx_team), cy=sy0 + sh / 2.0 + 2)


# ── Unsold: diagonal result stamp ────────────────────────────────────────────
def draw_unsold_stamp(canvas):
    import random
    sw, sh = 520, 204
    layer = Image.new('RGBA', (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    red = (227, 38, 54, 255)
    d.rounded_rectangle((6, 6, sw - 6, sh - 6), radius=16, outline=red, width=10)
    d.rounded_rectangle((22, 22, sw - 22, sh - 22), radius=10, outline=red, width=3)
    t = text_layer('UNSOLD', font('Teko-ExtraBold.ttf', 160), red, spacing=6)
    layer.alpha_composite(t, (int((sw - t.width) / 2), int((sh - t.height) / 2)))
    # worn-ink texture
    rnd = random.Random(7)
    noise = Image.new('L', (sw, sh), 255)
    nd = ImageDraw.Draw(noise)
    for _ in range(380):
        x, y = rnd.randint(0, sw), rnd.randint(0, sh)
        r = rnd.randint(1, 5)
        nd.ellipse((x - r, y - r, x + r, y + r), fill=rnd.randint(60, 150))
    noise = noise.filter(ImageFilter.GaussianBlur(0.8))
    layer.putalpha(ImageChops.multiply(layer.split()[-1], noise))
    # glow then rotate
    g = Image.new('RGBA', (sw + 80, sh + 80), (0, 0, 0, 0))
    gm = Image.new('L', g.size, 0)
    gm.paste(layer.split()[-1], (40, 40))
    gm = gm.filter(ImageFilter.GaussianBlur(14))
    g.paste(Image.new('RGBA', g.size, (227, 38, 54, 255)), (0, 0), gm.point(lambda a: int(a * 0.55)))
    g.alpha_composite(layer, (40, 40))
    g = g.rotate(14, resample=Image.BICUBIC, expand=True)
    canvas.alpha_composite(g, (int(762 - g.width / 2), int(812 - g.height / 2)))


# ── Entry point ──────────────────────────────────────────────────────────────
def render_card(values, photo_im=None, face=None):
    status_key = (values.get('status_key') or 'registered')
    if status_key not in PALETTES:
        status_key = 'registered'
    pal = dict(PALETTES[status_key])
    canvas = load_shell(status_key)
    # Registered only: wash the shell + UI accents with the tier primary color.
    if status_key == 'registered':
        tier_hex = values.get('tier_color') or ''
        pal.update(_palette_for_tier(tier_hex))
        canvas = grade_registered_shell(canvas, tier_hex)
    shell = canvas.copy()

    draw_header(canvas, values, pal)
    draw_sport_plate(canvas, values, status_key)
    draw_photo(canvas, photo_im, face, status_key, pal)
    draw_nameplate(canvas, status_key)
    draw_status_badge(canvas, status_key)
    if status_key == 'unsold':
        draw_unsold_stamp(canvas)
    draw_name_role(canvas, values, status_key, pal)
    role_sub = (values.get('role_sub') or '').strip().lower()
    if values.get('row1') is not None:
        tops = dedupe_cells(values.get('row1'))
        bottoms = dedupe_cells(values.get('row2'))
    else:
        tops = dedupe_cells(values.get('attr_top'), role_sub)
        bottoms = dedupe_cells(values.get('attr_bottom'), role_sub)
    draw_top_row(canvas, shell, tops, pal)
    if status_key == 'sold' and values.get('sold_amount_display'):
        draw_sold_panels(canvas, shell, values, pal)
    else:
        draw_bottom_row(canvas, shell, bottoms, pal)

    draw_footer_powered(canvas, pal)

    out = BytesIO()
    canvas.convert('RGB').save(
        out, format='JPEG', quality=94, optimize=True, subsampling=0, dpi=(72, 72))
    return out.getvalue()
