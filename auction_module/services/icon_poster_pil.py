# -*- coding: utf-8 -*-
"""Reserved / Icon Player poster, 1080x1920 (9:16).

Light stadium poster: tournament header, a gold shield framing the player's
photo on the face, the tier banner, the name banner and the team row.

The art (stadium, swooshes, shield, crown, banners) is an empty template,
``static/src/img/icon_poster/bg.jpg``; ``shield_mask.png`` marks the inside of
the shield. Everything that carries data is drawn here with Pillow. The blue
in the template is re-hued to the tier colour, gold stays gold.
"""
import colorsys
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from . import icon_player_poster as legacy
from . import player_card_pil as pc

W, H = 1080, 1920
_IMG = os.path.join(legacy._MODULE, 'static', 'src', 'img', 'icon_poster')
_RES = Image.LANCZOS

GOLD_HI, GOLD_MID, GOLD_LO = (255, 236, 150), (245, 188, 45), (190, 128, 18)
WHITE = (255, 255, 255)
DEFAULT_ACCENT = (18, 82, 190)
FNAME = 'Montserrat-Bold.ttf'

# Anchors measured on the template (1080x1920).
HDR_LOGO_C, HDR_LOGO_BOX = (205, 192), (265, 265)
HDR_DIVIDER_X = 368
HDR_TITLE_CY = 198
DATE_CY = 384
FACE_C = (539, 700)                # where the middle of the face sits in the shield
FACE_H = 210                       # face height every photo is zoomed to
EDGE_ZOOM = 1.3                    # extra zoom allowed to avoid a gap at a photo edge
MAX_UPSCALE = 6.0
TIER_C, TIER_W = (545, 1104), 540
NAME_C, NAME_W = (536, 1298), 620
TEAM_CY = 1506
TEAM_LOGO_CX, TEAM_LOGO_R = 290, 94
TEAM_DIVIDER_X = 422
TEAM_PILL = (458, 900)
FOOT_CY = 1698

_bg_cache = {}


# ── colour ──────────────────────────────────────────────────────────────────
def _luma(rgb):
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _accent(hex_color):
    """Tier colour, kept usable on a light poster. None = template blue."""
    raw = (hex_color or '').strip()
    if not raw:
        return None
    rgb = legacy._as_rgb(raw, DEFAULT_ACCENT)
    if _luma(rgb) > 215:
        return (150, 160, 178)
    if _luma(rgb) < 35:
        return (62, 68, 82)
    return rgb


def _shade(rgb, value, max_sat=0.88):
    """Same hue as ``rgb`` at a chosen brightness."""
    h, s, _v = colorsys.rgb_to_hsv(*(c / 255.0 for c in rgb))
    return tuple(int(c * 255) for c in colorsys.hsv_to_rgb(h, min(s, max_sat), value))


def _recolor(im, rgb):
    """Re-hue the blue of the template to ``rgb``."""
    import numpy as np

    him = im.convert('HSV')
    hsv = np.frombuffer(him.tobytes(), dtype=np.uint8).reshape((him.height, him.width, 3)).astype(np.float32)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    th, ts, tv = pc._rgb_to_hsv_u8(rgb)
    weight = np.clip((36.0 - np.abs(h - 150.0)) / 10.0, 0.0, 1.0)
    sat_k = max(0.08, min(1.1, ts / 215.0))
    gamma = max(0.66, min(1.45, 1.0 - (tv - 190.0) / 210.0))
    h2 = np.where(weight > 0, float(th), h)
    s2 = np.clip(s * (1.0 - weight * (1.0 - sat_k)), 0, 255)
    v2 = v * (1.0 - weight) + (255.0 * np.power(v / 255.0, gamma)) * weight
    out = np.clip(np.stack([h2, s2, v2], axis=-1), 0, 255).astype(np.uint8)
    # Blend in RGB so half-blue edge pixels never pass through a third hue.
    graded = Image.frombytes('HSV', im.size, out.tobytes()).convert('RGB')
    wimg = Image.frombytes('L', im.size, (weight * 255).astype(np.uint8).tobytes())
    return Image.composite(graded, im, wimg.point(lambda a: 255 if a > 0 else 0))


def _load_bg(accent):
    key = accent or 'default'
    hit = _bg_cache.get(key)
    if hit is None:
        base = Image.open(os.path.join(_IMG, 'bg.jpg')).convert('RGB')
        if base.size != (W, H):
            base = base.resize((W, H), _RES)
        hit = (base if accent is None else _recolor(base, accent)).convert('RGBA')
        _bg_cache[key] = hit
    return hit.copy()


# ── drawing helpers ─────────────────────────────────────────────────────────
def _text(text, fnt, fill=None, grad=None, shear=0.2, stroke=0, stroke_col=None, pad=40):
    """Italic display text with optional vertical gradient and outline."""
    asc, desc = fnt.getmetrics()
    size = (int(fnt.getlength(text)) + 2 * pad, asc + desc + 2 * pad)
    mask = Image.new('L', size, 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=fnt, fill=255)
    if shear:
        cy = size[1] / 2.0
        mask = mask.transform(size, Image.AFFINE, (1, shear, -shear * cy, 0, 1, 0), resample=Image.BICUBIC)
    face = pc.vgrad(size, grad[0], grad[1]) if grad else Image.new('RGBA', size, tuple(fill or WHITE) + (255,))
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    outline = None
    if stroke:
        outline = mask.filter(ImageFilter.MaxFilter(2 * stroke + 1))
        back = Image.new('RGBA', size, tuple(stroke_col or fill or WHITE) + (255,))
        back.putalpha(outline)
        layer.alpha_composite(back)
    face.putalpha(mask)
    layer.alpha_composite(face)
    bbox = (outline or mask).getbbox()
    return layer.crop(bbox) if bbox else layer


def _fit(text, max_w, start, minimum=20, shear=0.2, fname=FNAME):
    size = start
    while size > minimum:
        f = pc.font(fname, size)
        if f.getlength(text) + shear * size * 0.8 <= max_w:
            return f
        size -= 2
    return pc.font(fname, minimum)


def _clip_text(text, fnt, max_w):
    if fnt.getlength(text) <= max_w:
        return text
    while text and fnt.getlength(text + '…') > max_w:
        text = text[:-1]
    return text.rstrip(' ,.-') + '…'


def _wrap(words, count):
    """Split ``words`` into ``count`` lines of the most even length."""
    if count <= 1 or len(words) < 2:
        return [' '.join(words)]
    best = None
    for i in range(1, len(words) - count + 2):
        lines = [' '.join(words[:i])] + _wrap(words[i:], count - 1)
        widest = max(len(line) for line in lines)
        if best is None or widest < best[0]:
            best = (widest, lines)
    return best[1]


def _block_lines(text, max_w, max_h, start, minimum, shear=0.2):
    """Lines and font giving the largest type that fits the box."""
    words = text.split()
    best = None
    for count in range(1, min(3, len(words)) + 1):
        lines = _wrap(words, count)
        size = min(_fit(line, max_w, start, minimum, shear).size for line in lines)
        size = min(size, int(max_h / (count * 1.02)))
        if best is None or size > best[0] * 1.15:
            best = (size, lines)
    return best[1], pc.font(FNAME, best[0])


def _polygon(canvas, pts, top, bottom, shadow=True):
    """Anti-aliased gradient polygon with a soft drop shadow."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = 24
    x0, y0 = int(min(xs)) - pad, int(min(ys)) - pad
    size = (int(max(xs)) - x0 + pad, int(max(ys)) - y0 + pad)
    ss = 3
    mask = Image.new('L', (size[0] * ss, size[1] * ss), 0)
    ImageDraw.Draw(mask).polygon([((x - x0) * ss, (y - y0) * ss) for x, y in pts], fill=255)
    mask = mask.resize(size, _RES)
    if shadow:
        soft = ImageChops.offset(mask, 0, 6).filter(ImageFilter.GaussianBlur(8)).point(lambda a: int(a * 0.28))
        dark = Image.new('RGBA', size, (0, 0, 0, 255))
        dark.putalpha(soft)
        canvas.alpha_composite(dark, (x0, y0))
    face = pc.vgrad(size, top, bottom)
    face.putalpha(mask)
    canvas.alpha_composite(face, (x0, y0))


def _gold_line(canvas, box):
    ImageDraw.Draw(canvas).rectangle(box, fill=GOLD_MID + (255,))


def _soft_light(canvas, box, strength, blur):
    """White haze that keeps dark text readable over the art."""
    mask = Image.new('L', (W, H), 0)
    ImageDraw.Draw(mask).ellipse(box, fill=int(255 * strength))
    mask = mask.filter(ImageFilter.GaussianBlur(blur))
    layer = Image.new('RGBA', (W, H), WHITE + (255,))
    layer.putalpha(mask)
    canvas.alpha_composite(layer)


# ── logos ───────────────────────────────────────────────────────────────────
def _logo(raw):
    """(RGBA logo, backdrop colour or None). Backdrop means a plain opaque edge."""
    import numpy as np

    im = legacy._open_bytes(raw)
    if im is None:
        return None, None
    rgba = ImageOps.exif_transpose(im).convert('RGBA')
    if rgba.getchannel('A').getextrema()[0] < 40:
        box = rgba.getchannel('A').point(lambda a: 255 if a > 24 else 0).getbbox()
        return (rgba.crop(box) if box else rgba), None
    w, h = rgba.size
    arr = np.frombuffer(rgba.convert('RGB').tobytes(), dtype=np.uint8).reshape((h, w, 3)).astype(np.int32)
    border = np.concatenate([arr[0], arr[-1], arr[:, 0], arr[:, -1]])
    base = np.median(border, axis=0)
    if (np.abs(border - base).sum(axis=1) < 60).mean() < 0.80:
        return rgba, None
    return rgba, tuple(int(c) for c in base)


def _strip_backdrop(rgba, base):
    """Make the plain backdrop around a logo transparent."""
    import cv2
    import numpy as np

    w, h = rgba.size
    arr = np.frombuffer(rgba.convert('RGB').tobytes(), dtype=np.uint8).reshape((h, w, 3)).astype(np.int32)
    near = (np.abs(arr - np.array(base)).sum(axis=2) < 70).astype(np.uint8)
    padded = np.ascontiguousarray(np.pad(near, 1, constant_values=1))
    ff = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
    cv2.floodFill(padded, ff, (0, 0), 2, flags=4)       # only backdrop touching the border
    alpha = np.where(padded[1:-1, 1:-1] == 2, 0, 255).astype(np.uint8)
    soft = Image.frombytes('L', (w, h), alpha.tobytes())
    out = rgba.copy()
    out.putalpha(soft.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.8)))
    box = soft.getbbox()
    return out.crop(box) if box else out


def _header_logo(canvas, raw):
    logo, base = _logo(raw)
    if logo is None:
        return False
    if base is not None and _luma(base) > 200:
        logo = _strip_backdrop(logo, base)
    elif logo.getchannel('A').getextrema()[0] > 250:     # photo-like logo: round the corners
        corners = Image.new('L', logo.size, 0)
        ImageDraw.Draw(corners).rounded_rectangle(
            (0, 0, logo.width - 1, logo.height - 1), radius=int(min(logo.size) * 0.14), fill=255)
        logo.putalpha(corners)
    logo = ImageOps.contain(logo, HDR_LOGO_BOX, _RES)
    pc.put(canvas, logo, cx=HDR_LOGO_C[0], cy=HDR_LOGO_C[1])
    return True


# ── sections ────────────────────────────────────────────────────────────────
def _draw_header(canvas, spec, accent):
    ink, ink_lo = _shade(accent, 0.42), _shade(accent, 0.22)
    has_logo = _header_logo(canvas, spec.get('tournament_logo'))
    cx, max_w = (720, 640) if has_logo else (W // 2, 880)
    if has_logo:
        _gold_line(canvas, (HDR_DIVIDER_X, 88, HDR_DIVIDER_X + 3, 306))

    name = ' '.join((spec.get('tournament_name') or '').upper().split())
    season = (spec.get('season_line') or '').strip().upper()
    sub, sf = [], None
    if season:
        sf = _fit(season, max_w - 170, 36, 26, 0.16)
        sub = [season]
        if sf.getlength(season) + 0.16 * sf.size * 0.8 > max_w - 170:
            sub = _wrap(season.split(), 2)       # a long description takes two lines
            sf = min((_fit(line, max_w - 130, 28, 20, 0.16) for line in sub), key=lambda f: f.size)
            sub = [_clip_text(line, sf, max_w - 130) for line in sub]
    pill_h = 58 if len(sub) < 2 else 76

    lines, fnt = _block_lines(name, max_w, 228 if season else 280, 86, 30) if name else ([], None)
    if len(sub) > 1 and fnt and len(lines) * fnt.size > 188:
        fnt = pc.font(FNAME, int(188 / len(lines)))
    step = int(fnt.size * 1.04) if fnt else 0
    total = step * len(lines) + (pill_h + 18 if season else 0)
    y = HDR_TITLE_CY - total // 2
    for line in lines:
        t = _text(line, fnt, grad=(ink, ink_lo), stroke=1, stroke_col=ink_lo)
        pc.put(canvas, t, cx=cx, cy=y + step // 2)
        y += step

    if season:
        texts = [_text(line, sf, fill=ink_lo, shear=0.16) for line in sub]
        half, rise = max(t.width for t in texts) / 2.0 + 34, pill_h // 2
        cy = y + 15 + rise
        _polygon(canvas, [(cx - half + 16, cy - rise), (cx + half + 6, cy - rise),
                          (cx + half - 16, cy + rise), (cx - half - 6, cy + rise)],
                 GOLD_HI, GOLD_MID)
        for index, t in enumerate(texts):
            pc.put(canvas, t, cx=cx, cy=cy + int((index - (len(texts) - 1) / 2.0) * (sf.size + 7)))
        wing = min(70, int(max_w / 2.0 - half - 14))
        if wing > 14:
            _gold_line(canvas, (cx - half - 18 - wing, cy - 1, cx - half - 18, cy + 2))
            _gold_line(canvas, (cx + half + 18, cy - 1, cx + half + 18 + wing, cy + 2))


def _draw_dates(canvas, spec, accent):
    ink = _shade(accent, 0.30)
    segs = []
    if (spec.get('dates_line') or '').strip():
        segs.append(('\uf073', spec['dates_line'].strip().upper()))
    if (spec.get('venue_line') or '').strip():
        segs.append((pc.FA['location'], spec['venue_line'].strip().upper()))
    if not segs:
        return
    gap, limit = 58, 960

    def _width(row, fnt):
        icons = pc._fa(fnt.size + 4)
        return sum(icons.getlength(g) + 12 + fnt.getlength(t) for g, t in row) + gap * (len(row) - 1)

    size, rows = 30, [segs]
    while size > 24 and _width(segs, pc.font(FNAME, size)) > limit:
        size -= 1
    if len(segs) > 1 and _width(segs, pc.font(FNAME, size)) > limit:
        size, rows = 28, [[seg] for seg in segs]      # long venue gets its own row

    centres = [DATE_CY] if len(rows) == 1 else [DATE_CY - 22, DATE_CY + 18]
    for row, cy in zip(rows, centres):
        fnt = pc.font(FNAME, size)
        while fnt.size > 20 and _width(row, fnt) > limit:
            fnt = pc.font(FNAME, fnt.size - 1)
        over = _width(row, fnt) - limit
        if over > 0:
            glyph, label = row[-1]
            row[-1] = (glyph, _clip_text(label, fnt, fnt.getlength(label) - over))
        built = [(_text(g, pc._fa(fnt.size + 4), fill=ink, shear=0), _text(t, fnt, fill=ink, shear=0))
                 for g, t in row]
        total = sum(i.width + 12 + t.width for i, t in built) + gap * (len(built) - 1)
        x = int((W - total) / 2)
        for index, (icon, label) in enumerate(built):
            pc.put(canvas, icon, x=x, cy=cy)
            x += icon.width + 12
            pc.put(canvas, label, x=x, cy=cy)
            x += label.width
            if index < len(built) - 1:
                _gold_line(canvas, (x + gap // 2 - 1, cy - 22, x + gap // 2 + 1, cy + 22))
                x += gap


def _player(spec):
    """(photo, face box or None). The photo keeps its own background."""
    im = legacy._open_bytes(spec.get('player_photo'))
    if im is None:
        raise ValueError('player photograph could not be read')
    im = ImageOps.exif_transpose(im).convert('RGBA')
    flat = Image.new('RGBA', im.size, WHITE + (255,))
    flat.alpha_composite(im)
    return im, legacy._find_face(spec, flat.convert('RGB'))


def _frame_photo(photo, face, box):
    """Full-canvas layer: the photo zoomed and moved so the face is centred.

    The zoom follows the face, so a close-up and a full-length shot of any size
    end up with the head the same size in the same place. Where the photo runs
    out (a face close to its edge) a blurred copy of it fills the gap.
    """
    bx0, by0, bx1, by1 = box
    bw, bh = bx1 - bx0, by1 - by0
    iw, ih = photo.size
    cover = max(bw / float(iw), bh / float(ih))
    if face:
        cx, cy = face[0] + face[2] / 2.0, face[1] + face[3] / 2.0
        scale = max(FACE_H / float(face[3]), cover)
        reach = max((FACE_C[0] - bx0) / max(1.0, cx), (bx1 - FACE_C[0]) / max(1.0, iw - cx),
                    (FACE_C[1] - by0) / max(1.0, cy), (by1 - FACE_C[1]) / max(1.0, ih - cy))
        if reach > scale:          # zoom a little more before resorting to the fill
            scale = min(reach, scale * EDGE_ZOOM)
        scale = min(scale, max(cover, MAX_UPSCALE))
    else:
        scale = cover
        cx = iw / 2.0
        half = bh / 2.0 / scale
        cy = min(max(ih * 0.35, half), ih - half)
    anchor = FACE_C if face else (FACE_C[0], (by0 + by1) / 2.0)
    ox, oy = anchor[0] - cx * scale, anchor[1] - cy * scale

    # Resample only the part of the photo that lands inside the shield.
    left, top = max(bx0, ox), max(by0, oy)
    right, bottom = min(bx1, ox + iw * scale), min(by1, oy + ih * scale)
    size = (max(1, int(round(right - left))), max(1, int(round(bottom - top))))
    source = ((left - ox) / scale, (top - oy) / scale, (right - ox) / scale, (bottom - oy) / scale)
    part = photo.resize(size, _RES, box=(max(0.0, source[0]), max(0.0, source[1]),
                                          min(float(iw), source[2]), min(float(ih), source[3])))
    if scale > 1.15:
        alpha = part.getchannel('A')
        part = part.convert('RGB').filter(
            ImageFilter.UnsharpMask(radius=1.4, percent=60, threshold=2)).convert('RGBA')
        part.putalpha(alpha)

    layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    gaps = (left > bx0 + 1, top > by0 + 1, right < bx1 - 1, bottom < by1 - 1)
    if any(gaps) and photo.getchannel('A').getextrema()[0] > 250:
        fill = ImageOps.fit(photo.convert('RGB'), (bw, bh), _RES).filter(ImageFilter.GaussianBlur(26))
        layer.paste(fill.convert('RGBA'), (bx0, by0))
        part.putalpha(ImageChops.multiply(part.getchannel('A'), _soft_edges(part.size, gaps)))
    sharp = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    sharp.paste(part, (int(round(left)), int(round(top))))
    layer.alpha_composite(sharp)
    return layer


def _soft_edges(size, gaps, reach=46):
    """Mask fading the (left, top, right, bottom) sides flagged in ``gaps``."""
    w, h = size
    across = Image.new('L', (w, 1), 255)
    down = Image.new('L', (1, h), 255)
    for step in range(reach):
        value = int(255 * step / float(reach))
        if step < w:
            if gaps[0]:
                across.putpixel((step, 0), value)
            if gaps[2]:
                across.putpixel((w - 1 - step, 0), value)
        if step < h:
            if gaps[1]:
                down.putpixel((0, step), value)
            if gaps[3]:
                down.putpixel((0, h - 1 - step), value)
    return ImageChops.multiply(across.resize(size), down.resize(size))


def _draw_player(canvas, spec, accent):
    photo, face = _player(spec)
    shield = Image.open(os.path.join(_IMG, 'shield_mask.png')).convert('L')
    box = shield.point(lambda v: 255 if v > 40 else 0).getbbox()
    layer = _frame_photo(photo, face, box)
    layer.putalpha(ImageChops.multiply(layer.getchannel('A'), shield))
    canvas.alpha_composite(layer)
    # Shade the foot of the shield so the tier banner sits in front of the photo.
    ramp = Image.new('L', (1, H), 0)
    px = ramp.load()
    for y in range(940, 1070):
        px[0, y] = int(150 * min(1.0, (y - 940) / 100.0))
    shade = Image.new('RGBA', (W, H), _shade(accent, 0.18) + (255,))
    shade.putalpha(ImageChops.multiply(ramp.resize((W, H)), shield))
    canvas.alpha_composite(shade)


def _draw_tier(canvas, spec):
    label = ' '.join((spec.get('badge_label') or 'RESERVED').upper().split())
    fnt = _fit(label, TIER_W, 82, 30, 0.18)
    label = _clip_text(label, fnt, TIER_W)
    t = _text(label, fnt, grad=(GOLD_HI, (232, 156, 24)), shear=0.18, stroke=1, stroke_col=(120, 76, 6))
    pc.put(canvas, t, cx=TIER_C[0], cy=TIER_C[1], glow=(0, 0, 0), glow_r=6, glow_a=0.5)


def _draw_name(canvas, spec, accent):
    name = ' '.join((spec.get('player_name') or '').upper().split())
    if not name:
        return
    lines, fnt = _block_lines(name, NAME_W, 112, 104, 30)
    step = int(fnt.size * 1.02)
    y = NAME_C[1] - step * len(lines) // 2
    for line in lines:
        t = _text(line, fnt, fill=WHITE, stroke=1)
        pc.put(canvas, t, cx=NAME_C[0], cy=y + step // 2, glow=_shade(accent, 0.12), glow_r=6, glow_a=0.6)
        y += step


def _draw_team_logo(canvas, raw, team, ink):
    logo, base = _logo(raw)
    ss = 3
    d = TEAM_LOGO_R * 2
    disc = Image.new('RGBA', (d * ss, d * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(disc)
    fill = base or WHITE
    if logo is not None and base is None and logo.getchannel('A').getextrema()[0] < 40:
        import numpy as np
        arr = np.frombuffer(logo.resize((64, 64)).tobytes(), np.uint8).reshape((64, 64, 4))
        seen = arr[arr[..., 3] > 128][:, :3]
        if len(seen) and _luma(seen.mean(axis=0)) > 205:   # white artwork needs a dark disc
            fill = ink
    draw.ellipse((0, 0, d * ss - 1, d * ss - 1), fill=tuple(fill) + (255,))
    inner = d * ss
    if logo is not None:
        clear = logo.getchannel('A').getextrema()[0] < 40
        side = int(inner * (0.74 if clear else 0.86 if base else 1.0))
        art = ImageOps.contain(logo, (side, side), _RES) if (clear or base) else \
            ImageOps.fit(logo, (side, side), _RES)
        disc.alpha_composite(art, ((inner - art.width) // 2, (inner - art.height) // 2))
        round_mask = Image.new('L', disc.size, 0)
        ImageDraw.Draw(round_mask).ellipse((0, 0, inner - 1, inner - 1), fill=255)
        disc.putalpha(ImageChops.multiply(disc.getchannel('A'), round_mask))
    else:
        initials = ''.join(word[0] for word in team.split()[:3])
        t = _text(initials, pc.font(FNAME, 66 * ss), fill=ink, shear=0)
        disc.alpha_composite(t, ((inner - t.width) // 2, (inner - t.height) // 2))
    ImageDraw.Draw(disc).ellipse((1, 1, inner - 2, inner - 2), outline=GOLD_MID + (255,), width=7 * ss)
    pc.put(canvas, disc.resize((d, d), _RES), cx=TEAM_LOGO_CX, cy=TEAM_CY,
           glow=(0, 0, 0), glow_r=8, glow_a=0.18)


def _draw_team(canvas, spec, accent):
    team = ' '.join((spec.get('team_name') or '').upper().split())
    if not team:
        _soft_light(canvas, (160, 1360, 920, 1650), 0.9, 30)
        return
    ink = _shade(accent, 0.26)
    _draw_team_logo(canvas, spec.get('team_logo'), team, ink)
    _gold_line(canvas, (TEAM_DIVIDER_X, TEAM_CY - 82, TEAM_DIVIDER_X + 2, TEAM_CY + 82))
    left, right = TEAM_PILL
    _polygon(canvas, [(left + 30, TEAM_CY - 54), (right, TEAM_CY - 54),
                      (right - 30, TEAM_CY + 54), (left, TEAM_CY + 54)],
             (255, 214, 84), (238, 172, 30))
    room = right - left - 70
    lines, fnt = _block_lines(team, room, 92, 56, 22)
    step = int(fnt.size * 1.05)
    y = TEAM_CY - step * len(lines) // 2
    for line in lines:
        t = _text(_clip_text(line, fnt, room), fnt, fill=ink, stroke=1)
        pc.put(canvas, t, cx=(left + right) // 2, cy=y + step // 2)
        y += step


def _draw_footer(canvas, accent):
    ink = _shade(accent, 0.26)
    lab = _text('POWERED BY', pc.font('Montserrat-SemiBold.ttf', 24), fill=ink, shear=0.12)
    brand = legacy._brand_logo('#0b1f4d', 62, path=legacy._LOGO_NAVY_SVG)
    if brand is None:
        brand = _text('AUCTIONCHAMP', pc.font(FNAME, 40), fill=(11, 31, 77), shear=0.18)
    total = lab.width + 22 + brand.width
    x = int((W - total) / 2)
    pc.put(canvas, lab, x=x, cy=FOOT_CY)
    pc.put(canvas, brand, x=x + lab.width + 22, cy=FOOT_CY)
    _gold_line(canvas, (x - 96, FOOT_CY - 1, x - 24, FOOT_CY + 2))
    _gold_line(canvas, (x + total + 24, FOOT_CY - 1, x + total + 96, FOOT_CY + 2))


def render(spec):
    """Return JPEG bytes (1080x1920)."""
    chosen = _accent(spec.get('tier_color'))
    accent = chosen or DEFAULT_ACCENT
    canvas = _load_bg(chosen)
    _soft_light(canvas, (40, -40, 1040, 420), 0.72, 60)
    _soft_light(canvas, (150, 1600, 930, 1800), 0.55, 40)
    _draw_player(canvas, spec, accent)
    _draw_header(canvas, spec, accent)
    _draw_dates(canvas, spec, accent)
    _draw_tier(canvas, spec)
    _draw_name(canvas, spec, accent)
    _draw_team(canvas, spec, accent)
    _draw_footer(canvas, accent)
    out = BytesIO()
    canvas.convert('RGB').save(out, format='JPEG', quality=94, optimize=True, subsampling=0, dpi=(144, 144))
    return out.getvalue()
