# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp — Icon Player announcement posters (1080×1350 JPEG).
#
#  A floodlit night poster: the player over a dark stadium with gold brush
#  and splatter work, a chrome headline, and the name in brush script.
#
#  Pure Pillow composition. No browser rendering and no paid cutout API.
#  Photographs that already have transparency, or a plain studio backdrop,
#  are placed as a cutout. Every other photograph keeps its background and
#  is feathered into the stadium.
#
##############################################################################

import math
import os
import random
import re
from collections import deque
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W = 1080
H = 1350
FOOTER_H = 112
FOOTER_Y = H - FOOTER_H

NAVY = (7, 16, 36)
INK = (10, 22, 48)
# The Top 5 Bid Poster keeps its gold fixed across themes; so does this one.
GOLD = (232, 194, 90)
GOLD_DEEP = (168, 122, 32)
AMBER = (234, 164, 38)
WHITE = (255, 255, 255)

import logging

_logger = logging.getLogger(__name__)

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT_DIR = os.path.join(_MODULE, 'static', 'src', 'assets', 'fonts')
_STADIUM = os.path.join(_MODULE, 'static', 'img', 'top5_stadium_night.jpg')
_LOGO_SVG = os.path.join(_MODULE, 'static', 'src', 'assets', 'images', 'logo.svg')
# Navy lockup used on light footers (player cards, payment marker, PDF reports).
_LOGO_NAVY_SVG = os.path.join(_MODULE, 'static', 'img', 'logo_navy.svg')

_RESAMPLE = getattr(getattr(Image, 'Resampling', Image), 'LANCZOS', Image.LANCZOS)
_FONT_CACHE = {}
_BRAND_CACHE = {}
_STADIUM_CACHE = {}
_RADIAL_CACHE = {}


def decode_stored_image(value):
    """Raw image bytes from an Odoo Binary field. Empty or unreadable values are None."""
    import base64
    if not value:
        return None
    raw = value.encode('utf-8') if isinstance(value, str) else bytes(value)
    if raw[:2] == b'\xff\xd8' or raw[:8] == b'\x89PNG\r\n\x1a\n' or raw[:4] in (b'GIF8', b'RIFF'):
        return raw
    try:
        decoded = base64.b64decode(raw, validate=False)
    except Exception:
        return None
    if not decoded:
        return None
    return decoded


def poster_jpg_name(index, team_name, player_name=''):
    """01_TEAM_NAME_PLAYER_NAME.jpg"""
    def _slug(value, fallback):
        base = re.sub(r'[^A-Za-z0-9]+', '_', (value or '').strip()).strip('_')
        return (base or fallback).upper()

    parts = ['%02d' % int(index), _slug(team_name, 'TEAM')]
    if (player_name or '').strip():
        parts.append(_slug(player_name, 'PLAYER'))
    return '_'.join(parts) + '.jpg'


def zip_archive_name(tournament_name):
    base = re.sub(
        r'[^A-Za-z0-9]+', '_', (tournament_name or 'Tournament').strip()
    ).strip('_') or 'Tournament'
    return 'AuctionChamp_Reserved_Player_Posters_%s.zip' % base


def header_copy(description):
    """Gold-bar text: the tournament short description, with nothing added."""
    return ' '.join((description or '').split())


def _as_rgb(value, default):
    """A palette entry as an RGB tuple. Accepts '#rrggbb', '#rgb', or a tuple."""
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(max(0, min(255, int(channel))) for channel in value[:3])
    raw = (value or '').strip().lstrip('#') if isinstance(value, str) else ''
    if len(raw) == 3:
        raw = ''.join(ch * 2 for ch in raw)
    if not re.fullmatch(r'[0-9A-Fa-f]{6}', raw or ''):
        return tuple(default)
    return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))


def _theme(spec):
    """Poster colours for this tournament's theme.

    ``spec['palette']`` carries the same base/panel/deep values the Top 5 Bid
    Poster derives from ``_top_bid_palette``, so both posters read as one set.
    Without a palette the poster falls back to its own navy and the
    tournament's kanban accent.
    """
    palette = spec.get('palette') or {}
    base = _as_rgb(palette.get('base'), NAVY)
    return {
        'base': base,
        # The poster is a night shot, so the theme colour only tints the black.
        'night': tuple(int(channel * 0.42) for channel in base),
        'panel': _as_rgb(palette.get('panel'), spec.get('accent') or (18, 74, 158)),
        'deep': _as_rgb(palette.get('deep'), tuple(int(channel * 0.55) for channel in base)),
        'bright': _as_rgb(palette.get('bright'), GOLD),
        'ink': _as_rgb(palette.get('ink'), INK),
        'gold': GOLD,
        'gold_deep': GOLD_DEEP,
        'amber': AMBER,
    }


def parse_accent(hex_color, fallback=(18, 74, 158)):
    """Tournament kanban colour, kept dark enough to sit on navy."""
    raw = (hex_color or '').strip().lstrip('#')
    if len(raw) == 3:
        raw = ''.join(ch * 2 for ch in raw)
    if not re.fullmatch(r'[0-9A-Fa-f]{6}', raw or ''):
        return fallback
    rgb = tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    if lum > 190:
        rgb = tuple(int(channel * 0.42) for channel in rgb)
    elif lum < 35:
        return fallback
    return rgb


def render_icon_player_poster(spec):
    """Return JPEG bytes, 1080x1920 (9:16) poster in the tier colour.

    Falls back to the older 1080x1350 renderer if the new one fails.
    """
    try:
        from . import icon_poster_pil
        return icon_poster_pil.render(spec)
    except Exception:
        _logger.exception('Reserved poster: new renderer failed, using legacy layout')
        return _render_legacy_poster(spec)


def _render_legacy_poster(spec):
    """Return JPEG bytes, exactly 1080×1350.

    ``spec`` keys: tournament_name, season_line, description, tournament_logo,
    tournament_type (cricket/football/badminton/kabaddi), accent, player_name,
    player_meta, badge_label, player_photo, team_name, team_logo, owner_name,
    owner_photo. Image values are raw file bytes or None.
    ``face_finder`` is an optional callable taking a PIL image and returning
    (x, y, w, h) for the face, used to centre the player and owner portraits.
    """
    theme = _theme(spec)
    seed = sum(ord(ch) for ch in (spec.get('player_name') or 'player'))
    canvas = Image.new('RGBA', (W, H), theme['night'] + (255,))
    _paint_background(canvas, theme, seed)
    # Splatter belongs behind the player; only the embers drift in front.
    _paint_splatter(canvas, theme, seed)
    _paint_player(canvas, spec, theme)
    _paint_embers(canvas, seed)
    _paint_slogans(canvas, theme, spec.get('tournament_type'))
    _paint_header(canvas, spec, theme)
    _paint_name_block(canvas, spec, theme, seed)
    _paint_identity(canvas, spec, theme)
    _paint_footer(canvas, theme)

    plate = Image.new('RGB', (W, H), theme['base'])
    plate.paste(canvas, mask=canvas.split()[-1])
    out = BytesIO()
    plate.save(out, format='JPEG', quality=93, optimize=True, subsampling=0, dpi=(144, 144))
    return out.getvalue()


def _font(filename, size, fallback='DejaVuSans-Bold.ttf'):
    size = max(8, int(size))
    key = (filename, size)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    candidates = [
        os.path.join(_FONT_DIR, filename),
        '/usr/share/fonts/truetype/dejavu/%s' % fallback,
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    ]
    font = None
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                font = ImageFont.truetype(path, size)
                break
            except Exception:
                continue
    if font is None:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _text_wh(font, text):
    text = text or ''
    if hasattr(font, 'getbbox'):
        box = font.getbbox(text)
        return box[2] - box[0], box[3] - box[1]
    return font.getsize(text)


def _wrap_words(text, font, max_w):
    words = (text or '').split()
    if not words:
        return []
    lines = []
    current = words[0]
    for word in words[1:]:
        trial = current + ' ' + word
        if _text_wh(font, trial)[0] <= max_w:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _fit_block(text, filename, max_w, max_size, min_size, max_lines):
    text = ' '.join((text or '').split())
    chosen = _font(filename, min_size)
    lines = _wrap_words(text, chosen, max_w)[:max_lines] or ['']
    for size in range(int(max_size), int(min_size) - 1, -2):
        font = _font(filename, size)
        wrapped = _wrap_words(text, font, max_w)
        if len(wrapped) <= max_lines and all(_text_wh(font, line)[0] <= max_w for line in wrapped):
            return font, wrapped or ['']
    return chosen, lines


def _draw_tracked(draw, xy, text, font, fill, tracking):
    x, y = xy
    for ch in text or '':
        draw.text((x, y), ch, font=font, fill=fill)
        x += _text_wh(font, ch)[0] + tracking
    return x


def _initials(name):
    parts = [part for part in re.split(r'\s+', (name or '').strip()) if part]
    if not parts:
        return 'AC'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _open_bytes(raw):
    if not raw:
        return None
    try:
        im = Image.open(BytesIO(raw))
        im.load()
        return im
    except Exception:
        return None


def _face_crop(im, width, height, face, head=0.46, drop=0.40):
    """Crop width×height around the face, measured in the source pixels.

    Cropping before the resize is what lets the face actually be centred: a
    cover-crop of a portrait source has no horizontal slack to shift into.
    ``head`` is the share of the output height the face should fill and
    ``drop`` is where its centre sits, leaving hair above and chin below.
    """
    im = im.convert('RGB')
    iw, ih = im.size
    ratio = width / float(height)
    fx, fy, fw, fh = face
    want_h = fh / max(0.12, head)
    want_w = want_h * ratio
    if want_w < fw / 0.5:
        want_w = fw / 0.5
        want_h = want_w / ratio
    if want_w > iw or want_h > ih:
        if (iw / float(ih)) > ratio:
            want_h = float(ih)
            want_w = want_h * ratio
        else:
            want_w = float(iw)
            want_h = want_w / ratio
    cx = fx + fw / 2.0
    cy = fy + fh / 2.0
    left = min(max(0.0, cx - want_w / 2.0), max(0.0, iw - want_w))
    top = min(max(0.0, cy - drop * want_h), max(0.0, ih - want_h))
    box = (
        int(round(left)), int(round(top)),
        int(round(left + want_w)), int(round(top + want_h)),
    )
    return im.crop(box).resize((width, height), _RESAMPLE)


def _cover(im, width, height, focus_y=0.22, face=None, head=0.46, drop=0.40):
    """Fill width×height, centred on the face when one was found."""
    im = im.convert('RGB')
    sw, sh = im.size
    if not sw or not sh:
        return Image.new('RGB', (width, height), NAVY)
    if face:
        return _face_crop(im, width, height, face, head=head, drop=drop)
    scale = max(width / float(sw), height / float(sh))
    nw = max(width, int(round(sw * scale)))
    nh = max(height, int(round(sh * scale)))
    im = im.resize((nw, nh), _RESAMPLE)
    left = max(0, (nw - width) // 2)
    top = int(round((nh - height) * focus_y))
    top = max(0, min(top, nh - height))
    return im.crop((left, top, left + width, top + height))


def _contain(im, box_w, box_h):
    im = im.convert('RGBA')
    sw, sh = im.size
    if not sw or not sh:
        return im
    scale = min(box_w / float(sw), box_h / float(sh))
    nw = max(1, int(round(sw * scale)))
    nh = max(1, int(round(sh * scale)))
    return im.resize((nw, nh), _RESAMPLE)


def _circle(im, size, focus_y=0.18, face=None):
    covered = _cover(im, size, size, focus_y, face=face, head=0.54, drop=0.46).convert('RGBA')
    mask = Image.new('L', (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    covered.putalpha(mask)
    return covered


def _rounded_paste(base, image, box, radius, fill, gold=GOLD):
    x0, y0, x1, y1 = box
    plate = Image.new('RGBA', (x1 - x0, y1 - y0), fill + (255,))
    if image is not None:
        contained = _contain(image, plate.size[0] - 16, plate.size[1] - 16)
        px = (plate.size[0] - contained.size[0]) // 2
        py = (plate.size[1] - contained.size[1]) // 2
        plate.alpha_composite(contained, (px, py))
    mask = Image.new('L', plate.size, 0)
    draw = ImageDraw.Draw(mask)
    try:
        draw.rounded_rectangle((0, 0, plate.size[0] - 1, plate.size[1] - 1), radius=radius, fill=255)
    except Exception:
        draw.rectangle((0, 0, plate.size[0] - 1, plate.size[1] - 1), fill=255)
    out = Image.new('RGBA', plate.size, (0, 0, 0, 0))
    out.paste(plate, mask=mask)
    base.alpha_composite(out, (x0, y0))
    stroke = ImageDraw.Draw(base)
    try:
        stroke.rounded_rectangle(box, radius=radius, outline=gold + (255,), width=3)
    except Exception:
        stroke.rectangle(box, outline=gold + (255,), width=3)


def _radial(diameter, rgb, peak):
    diameter = int(diameter)
    key = (diameter, rgb, int(peak))
    cached = _RADIAL_CACHE.get(key)
    if cached is not None:
        return cached.copy()
    mask = Image.new('L', (diameter, diameter), 0)
    px = mask.load()
    center = (diameter - 1) / 2.0
    radius = diameter / 2.0
    for y in range(diameter):
        dy = (y - center) / radius
        for x in range(diameter):
            dist = math.sqrt(((x - center) / radius) ** 2 + dy ** 2)
            if dist >= 1:
                continue
            px[x, y] = int(peak * (1 - dist) ** 2)
    glow = Image.new('RGBA', (diameter, diameter), rgb + (0,))
    glow.putalpha(mask)
    _RADIAL_CACHE[key] = glow
    return glow.copy()


def _hgradient(width, height, left, right):
    row = Image.new('RGB', (width, 1))
    px = row.load()
    span = max(width - 1, 1)
    for x in range(width):
        t = x / float(span)
        px[x, 0] = tuple(int(left[i] * (1 - t) + right[i] * t) for i in range(3))
    return row.resize((width, height), Image.NEAREST)


def _vstops(width, height, stops):
    """Vertical gradient through ordered (position, rgb) stops."""
    height = max(1, int(height))
    stops = sorted(stops, key=lambda stop: stop[0])
    column = Image.new('RGB', (1, height))
    px = column.load()
    span = max(height - 1, 1)
    for y in range(height):
        t = y / float(span)
        low, high = stops[0], stops[-1]
        for index in range(len(stops) - 1):
            if stops[index][0] <= t <= stops[index + 1][0]:
                low, high = stops[index], stops[index + 1]
                break
        k = (t - low[0]) / max(1e-6, high[0] - low[0])
        k = min(1.0, max(0.0, k))
        px[0, y] = tuple(int(low[1][i] * (1 - k) + high[1][i] * k) for i in range(3))
    return column.resize((max(1, int(width)), height), Image.NEAREST)


# Polished gold. The bright/dark alternation is what reads as metal rather
# than as a flat gold fill.
_GOLD_METAL = (
    (0.00, (255, 251, 226)),
    (0.13, (253, 228, 142)),
    (0.33, (231, 177, 51)),
    (0.49, (175, 117, 20)),
    (0.59, (247, 207, 97)),
    (0.80, (255, 237, 164)),
    (1.00, (146, 95, 14)),
)

_SILVER = (
    (0.00, (255, 255, 255)),
    (0.40, (248, 250, 253)),
    (0.60, (201, 211, 226)),
    (0.80, (240, 245, 251)),
    (1.00, (170, 181, 201)),
)


def _stadium(base):
    """Night stadium, washed towards the theme's base colour."""
    cached = _STADIUM_CACHE.get(base)
    if cached is not None:
        return cached.copy()
    im = _open_bytes(open(_STADIUM, 'rb').read()) if os.path.isfile(_STADIUM) else None
    if im is None:
        im = Image.new('RGB', (W, H), base)
    else:
        im = _cover(im, W, H, focus_y=0.28)
        im = ImageEnhance.Brightness(im).enhance(0.42)
        im = ImageEnhance.Color(im).enhance(0.72)
        veil = Image.new('RGB', (W, H), base)
        im = Image.blend(im, veil, 0.46)
    _STADIUM_CACHE[base] = im
    return im.copy()


def _raster_svg(svg_text, height):
    """Rasterize an SVG with the server's gdk-pixbuf loader, then cairosvg."""
    import tempfile
    try:
        import ctypes
        from ctypes import POINTER, Structure, c_bool, c_char_p, c_int, c_uint32, c_void_p

        class _GError(Structure):
            _fields_ = [('domain', c_uint32), ('code', c_int), ('message', c_char_p)]

        lib = ctypes.CDLL('libgdk_pixbuf-2.0.so.0')
        lib.gdk_pixbuf_new_from_file_at_scale.argtypes = [
            c_char_p, c_int, c_int, c_bool, POINTER(POINTER(_GError)),
        ]
        lib.gdk_pixbuf_new_from_file_at_scale.restype = c_void_p
        for name, restype in (
            ('gdk_pixbuf_get_width', c_int),
            ('gdk_pixbuf_get_height', c_int),
            ('gdk_pixbuf_get_rowstride', c_int),
            ('gdk_pixbuf_get_n_channels', c_int),
            ('gdk_pixbuf_get_pixels', c_void_p),
        ):
            fn = getattr(lib, name)
            fn.argtypes = [c_void_p]
            fn.restype = restype
        # Without argtypes ctypes cuts the 64-bit pointer to an int, and the
        # whole server segfaults when the image was allocated on a worker thread.
        unref = ctypes.CDLL('libgobject-2.0.so.0').g_object_unref
        unref.argtypes = [c_void_p]
        unref.restype = None
        handle = tempfile.NamedTemporaryFile(suffix='.svg', delete=False)
        try:
            handle.write(svg_text.encode('utf-8'))
            handle.close()
            err = POINTER(_GError)()
            ptr = lib.gdk_pixbuf_new_from_file_at_scale(
                handle.name.encode('utf-8'), -1, int(height), True, ctypes.byref(err),
            )
        finally:
            try:
                os.remove(handle.name)
            except Exception:
                pass
        if not ptr:
            raise RuntimeError('gdk pixbuf returned nothing')
        try:
            width = lib.gdk_pixbuf_get_width(ptr)
            height_px = lib.gdk_pixbuf_get_height(ptr)
            stride = lib.gdk_pixbuf_get_rowstride(ptr)
            channels = lib.gdk_pixbuf_get_n_channels(ptr)
            raw = ctypes.string_at(lib.gdk_pixbuf_get_pixels(ptr), stride * height_px)
        finally:
            unref(ptr)
        if channels == 4:
            image = Image.frombytes('RGBA', (width, height_px), raw, 'raw', 'RGBA', stride, 1)
        else:
            image = Image.frombytes('RGB', (width, height_px), raw, 'raw', 'RGB', stride, 1).convert('RGBA')
        return image
    except Exception:
        try:
            import cairosvg
            png = cairosvg.svg2png(bytestring=svg_text.encode('utf-8'), output_height=int(height))
            return Image.open(BytesIO(png)).convert('RGBA')
        except Exception:
            return None


def _brand_logo(fill, height, path=None):
    """The AuctionChamp lockup, the same SVG the other pages and posters use.

    ``path`` selects the navy file for a light footer. Otherwise the white
    file is recolored, which is how the dark posters ink the mark.
    """
    source = path or _LOGO_SVG
    key = (source, fill, height)
    cached = _BRAND_CACHE.get(key)
    if cached is not None:
        return cached.copy()
    image = None
    if os.path.isfile(source):
        try:
            with open(source, 'r', encoding='utf-8') as handle:
                svg = handle.read()
            if source == _LOGO_SVG:
                svg = svg.replace('fill="white"', 'fill="%s"' % fill)
            image = _raster_svg(svg, height * 4)
            if image is not None:
                image = _contain(image, int(height * 7.2), height)
        except Exception:
            image = None
    _BRAND_CACHE[key] = image
    return image.copy() if image is not None else None


def _edge_fade(size, left=0, right=0, top=0, bottom=0):
    """Mask that ramps to transparent over the given border widths."""
    width, height = size
    mask = Image.new('L', size, 255)
    if left or right:
        row = Image.new('L', (width, 1), 255)
        px = row.load()
        for x in range(width):
            value = 255
            if left and x < left:
                value = min(value, int(255 * x / float(left)))
            if right and x > width - right:
                value = min(value, int(255 * (width - x) / float(right)))
            px[x, 0] = max(0, value)
        mask = ImageChops.multiply(mask, row.resize(size, Image.BILINEAR))
    if top or bottom:
        column = Image.new('L', (1, height), 255)
        px = column.load()
        for y in range(height):
            value = 255
            if top and y < top:
                value = min(value, int(255 * y / float(top)))
            if bottom and y > height - bottom:
                value = min(value, int(255 * (height - y) / float(bottom)))
            px[0, y] = max(0, value)
        mask = ImageChops.multiply(mask, column.resize(size, Image.BILINEAR))
    return mask


def _duotone(im, dark, light):
    return ImageOps.colorize(im.convert('L'), black=dark, white=light).convert('RGBA')


def _floodlight(canvas, centre, diameter, rgb, peak):
    glow = _radial(diameter, rgb, peak)
    canvas.alpha_composite(glow, (int(centre[0] - diameter / 2), int(centre[1] - diameter / 2)))


def _paint_background(canvas, theme, seed):
    """Floodlit stadium at night, dropped almost to black."""
    night = theme['night']
    stadium = _stadium(theme['base'])
    stadium = ImageEnhance.Brightness(stadium).enhance(0.62)
    stadium = ImageEnhance.Color(stadium).enhance(0.45)
    veil = Image.new('RGB', (W, H), night)
    canvas.alpha_composite(Image.blend(stadium, veil, 0.52).convert('RGBA'), (0, 0))

    # Floodlight banks: two low on the sides, one washing the player.
    _floodlight(canvas, (120, 760), 720, (255, 206, 128), 74)
    _floodlight(canvas, (980, 700), 760, (255, 198, 112), 82)
    _floodlight(canvas, (540, 240), 900, (255, 226, 170), 46)
    _floodlight(canvas, (860, 170), 520, theme['panel'], 54)

    # Vignette so the corners fall away and the centre carries the subject.
    vignette = Image.new('RGBA', (W, H), night + (255,))
    inner = _radial(int(W * 1.5), (255, 255, 255), 255)
    keep = Image.new('L', (W, H), 0)
    keep.paste(inner.getchannel('A'), (int((W - W * 1.5) / 2), int((H - W * 1.5) / 2)))
    vignette.putalpha(ImageOps.invert(keep).point(lambda value: int(value * 0.72)))
    canvas.alpha_composite(vignette)


def _brush_band(width, height, seed=0):
    """Mask of a single brush stroke: tapered ends, wobbly edges, dry gaps."""
    rng = random.Random(seed)
    mask = Image.new('L', (max(1, width), max(1, height)), 0)
    pen = ImageDraw.Draw(mask)
    mid = height / 2.0
    top, bottom = [], []
    steps = 48
    for index in range(steps + 1):
        t = index / float(steps)
        x = t * (width - 1)
        taper = min(1.0, (1 - abs(2 * t - 1)) * 3.4)
        half = (height * 0.44) * taper
        wobble = rng.uniform(-height * 0.07, height * 0.07)
        top.append((x, mid - half + wobble))
        bottom.append((x, mid + half + wobble * 0.5))
    pen.polygon(top + list(reversed(bottom)), fill=255)
    for _ in range(max(2, width // 24)):
        sx = rng.uniform(width * 0.04, width * 0.96)
        sy = rng.uniform(mid - height * 0.34, mid + height * 0.34)
        run = rng.uniform(width * 0.02, width * 0.09)
        pen.line((sx, sy, sx + run, sy + rng.uniform(-2, 2)), fill=0, width=rng.randint(1, 3))
    return mask.filter(ImageFilter.GaussianBlur(0.9))


def _splatter_mask(size, seed, drops=90):
    """Flecks and thrown streaks, the way a loaded brush lands."""
    rng = random.Random(seed)
    width, height = size
    mask = Image.new('L', size, 0)
    pen = ImageDraw.Draw(mask)
    for _ in range(drops):
        cx, cy = rng.uniform(0, width), rng.uniform(0, height)
        radius = rng.uniform(0.8, 6.5)
        pen.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=rng.randint(110, 255),
        )
    for _ in range(max(1, drops // 3)):
        cx, cy = rng.uniform(0, width), rng.uniform(0, height)
        run = rng.uniform(12, 90)
        slope = rng.uniform(-0.55, 0.55)
        pen.line((cx, cy, cx + run, cy + run * slope), fill=rng.randint(100, 215),
                 width=rng.randint(1, 3))
    return mask


def _paint_splatter(canvas, theme, seed):
    """Thrown gold paint across the background."""
    gold = theme['amber']
    for index, (box, drops, alpha) in enumerate((
        ((0, 280, 560, 1000), 140, 0.58),
        ((520, 220, W, 920), 130, 0.52),
        ((80, 820, 1000, 1150), 100, 0.44),
    )):
        width, height = box[2] - box[0], box[3] - box[1]
        mask = _splatter_mask((width, height), seed + index * 17, drops)
        mask = ImageChops.multiply(mask, _edge_fade(
            (width, height), left=90, right=90, top=70, bottom=70,
        ))
        layer = Image.new('RGBA', (width, height), gold + (255,))
        layer.putalpha(mask.point(lambda value: int(value * alpha)))
        canvas.alpha_composite(layer, (box[0], box[1]))


def _paint_embers(canvas, seed):
    """Sparks drifting in front of the subject."""
    embers = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    pen = ImageDraw.Draw(embers)
    rng = random.Random(seed + 91)
    for _ in range(54):
        x, y = rng.uniform(0, W), rng.uniform(150, 1090)
        radius = rng.uniform(1.0, 2.8)
        pen.ellipse((x - radius, y - radius, x + radius, y + radius),
                    fill=(255, 214, 146, rng.randint(110, 230)))
    canvas.alpha_composite(embers.filter(ImageFilter.GaussianBlur(0.8)))


def _script_font(size):
    """Brush script, for the player's name and the hand-lettered slogan."""
    return _font('KaushanScript-Regular.ttf', size, fallback='DejaVuSans-Bold.ttf')


def _stack_tracked(canvas, lines, origin, font, fill, tracking, leading):
    draw = ImageDraw.Draw(canvas)
    x, y = origin
    for line in lines:
        _draw_tracked(draw, (x, y), line, font, fill, tracking)
        y += leading
    return y


# Fixed lettering from the poster design. Left stack is shared; the brush
# script and value list follow the tournament game / sport.
_SLOGAN_LEFT = ('PLAY', 'LEAD', 'INSPIRE')
_SLOGAN_KICKER = 'MEET OUR VALUABLE'
_SPORT_SLOGANS = {
    'cricket': {
        'script': ('CRICKET', 'IS OUR', 'PASSION'),
        'values': ('CRICKET', 'FRIENDSHIP', 'PASSION', 'CHAMPIONS'),
    },
    'football': {
        'script': ('UNITED', 'BY', 'FOOTBALL'),
        'values': ('FOOTBALL', 'FRIENDSHIP', 'PASSION', 'GLORY'),
    },
    'badminton': {
        'script': ('ONE COURT.', 'ONE TEAM.', 'ONE DREAM.'),
        'values': ('BADMINTON', 'FRIENDSHIP', 'DEDICATION', 'VICTORY'),
    },
    'kabaddi': {
        'script': ('BORN TO RAID.', 'BUILT TO RULE.'),
        'values': ('KABADDI', 'POWER', 'AGGRESSION', 'CHAMPIONS'),
    },
}


def _sport_slogans(sport):
    """Brush-script + value lines for the given tournament game."""
    key = (sport or 'cricket').strip().lower()
    return _SPORT_SLOGANS.get(key) or _SPORT_SLOGANS['cricket']


def _paint_slogans(canvas, theme, sport=None):
    """The hand-lettered edges: tracked caps left, brush script right."""
    slogans = _sport_slogans(sport)
    label = _font('Montserrat-Bold.ttf', 23)
    _stack_tracked(canvas, _SLOGAN_LEFT, (52, 356), label, (238, 242, 248), 7, 42)

    # The script block rises to the right, each line stepped in.
    script = _script_font(44)
    lines = slogans['script']
    block_h = max(230, 20 + 70 * len(lines))
    block = Image.new('RGBA', (460, block_h), (0, 0, 0, 0))
    pen = ImageDraw.Draw(block)
    y = 0
    for index, line in enumerate(lines):
        pen.text((index * 24, y), line, font=script, fill=(228, 234, 242, 226))
        y += 70
    block = block.rotate(9, resample=Image.BICUBIC, expand=True)
    bbox = block.getchannel('A').getbbox()
    if bbox:
        block = block.crop(bbox)
    canvas.alpha_composite(block, (W - block.size[0] - 40, 436))

    # The values sit under the script, right aligned, clear of the player.
    small = _font('Montserrat-Bold.ttf', 17)
    draw = ImageDraw.Draw(canvas)
    y = 712
    for line in slogans['values']:
        tracking = 5
        span = _text_wh(small, line)[0] + tracking * (len(line) - 1)
        _draw_tracked(draw, (W - 48 - span, y), line, small, (202, 211, 226), tracking)
        y += 30


def _title_lines(text, max_w):
    """The tournament name on one line, shrunk to fit the header width.

    Only a name too long for the smallest size wraps onto a second line.
    """
    text = ' '.join((text or 'TOURNAMENT').upper().split()) or 'TOURNAMENT'
    for size in range(42, 21, -1):
        font = _font('Oswald-Bold.ttf', size)
        if _text_wh(font, text)[0] <= max_w:
            return font, [text]
    return _fit_block(text, 'Oswald-Bold.ttf', max_w, 26, 18, 2)


def _paint_header(canvas, spec, theme):
    draw = ImageDraw.Draw(canvas)
    gold, gold_deep, ink = theme['gold'], theme['gold_deep'], theme['ink']
    logo = _open_bytes(spec.get('tournament_logo'))
    box = (36, 26, 172, 162)
    _rounded_paste(canvas, logo, box, 20, theme['deep'], gold)
    if logo is None:
        mark = _initials(spec.get('tournament_name'))
        font = _font('Oswald-Bold.ttf', 54)
        tw, th = _text_wh(font, mark)
        draw.text(
            ((box[0] + box[2] - tw) / 2, (box[1] + box[3] - th) / 2 - 6),
            mark, font=font, fill=gold,
        )

    text_x = 196
    # The second portrait occupies the upper right, so the name stops short of
    # it and stays on one line.
    max_w = 600
    title_font, title_lines = _title_lines(
        (spec.get('tournament_name') or 'TOURNAMENT').upper(), max_w,
    )
    season = (spec.get('season_line') or '').strip().upper()
    subtitle = (spec.get('description') or '').strip().upper()
    sub_font, sub_lines = (None, [])
    if subtitle:
        sub_font, sub_lines = _fit_block(subtitle, 'Montserrat-SemiBold.ttf', max_w, 18, 13, 2)

    bar_h = 40
    gap = 14
    block_h = len(title_lines) * (title_font.size + 4)
    if season:
        block_h += bar_h + gap
    if sub_lines:
        block_h += len(sub_lines) * (sub_font.size + 6) + 8
    y = 28 + max(0, (160 - block_h) // 2)
    for line in title_lines:
        draw.text((text_x, y), line, font=title_font, fill=gold)
        y += title_font.size + 2
    y += gap
    if season:
        season_font = _font('Montserrat-Bold.ttf', 20)
        while getattr(season_font, 'size', 20) > 12 and _text_wh(season_font, season)[0] > max_w - 40:
            season_font = _font('Montserrat-Bold.ttf', season_font.size - 1)
        sw, sh = _text_wh(season_font, season)
        bar_w = min(max_w, sw + 40)
        bar = _hgradient(bar_w, bar_h, gold_deep, gold).convert('RGBA')
        canvas.alpha_composite(bar, (text_x, y))
        draw.text((text_x + 18, y + max(0, (bar_h - sh) // 2) - 2), season, font=season_font, fill=ink)
        y += bar_h + 10
    if sub_lines and sub_font:
        for line in sub_lines:
            draw.text((text_x, y), line, font=sub_font, fill=WHITE)
            y += sub_font.size + 4
        draw.line((text_x, y + 4, text_x + min(max_w, 520), y + 4), fill=gold + (180,), width=2)


def _find_face(spec, im):
    """(x, y, w, h) of the subject's face, or None.

    The caller supplies the detector, which keeps this module free of the
    Odoo environment while still using the shared YuNet detection.
    """
    finder = spec.get('face_finder')
    if not callable(finder) or im is None:
        return None
    try:
        box = finder(im)
    except Exception:
        return None
    if not box or len(box) != 4:
        return None
    x, y, width, height = (float(value) for value in box)
    if width <= 1 or height <= 1:
        return None
    return x, y, width, height


def _transparent_fraction(im):
    if im.mode != 'RGBA':
        return 0
    alpha = im.getchannel('A')
    hist = alpha.histogram()
    clear = sum(hist[:16])
    return clear / float(max(1, im.size[0] * im.size[1]))


def _studio_cutout(im):
    """Drop a plain backdrop connected to the photo edges. Return None if unsure."""
    rgba = im.convert('RGBA')
    w, h = rgba.size
    if w < 40 or h < 40:
        return None
    scale = 400.0 / max(w, h)
    if scale < 1:
        small = rgba.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.BILINEAR)
    else:
        small = rgba
    sw, sh = small.size
    rgb = small.convert('RGB')
    pix = rgb.load()
    # A studio backdrop is often only the top and sides. The body can touch
    # the bottom edge, so the backdrop is the colour shared by most of the border.
    border = []
    step = 2
    for x in range(0, sw, step):
        border.append(pix[x, 0])
        border.append(pix[x, sh - 1])
    for y in range(0, sh, step):
        border.append(pix[0, y])
        border.append(pix[sw - 1, y])
    buckets = {}
    for red, green, blue in border:
        key = (red // 18, green // 18, blue // 18)
        buckets.setdefault(key, []).append((red, green, blue))
    dominant = max(buckets.values(), key=len)
    if len(dominant) < len(border) * 0.34:
        return None
    base = tuple(sum(pixel[channel] for pixel in dominant) / float(len(dominant)) for channel in range(3))
    spread = sum(
        abs(pixel[channel] - base[channel]) for pixel in dominant for channel in range(3)
    ) / float(len(dominant))
    if spread > 28:
        return None
    tolerance = 72
    visited = bytearray(sw * sh)
    queue = deque()

    def _push(x, y):
        index = y * sw + x
        if visited[index]:
            return
        red, green, blue = pix[x, y]
        if abs(red - base[0]) + abs(green - base[1]) + abs(blue - base[2]) > tolerance:
            return
        visited[index] = 1
        queue.append((x, y))

    for x in range(sw):
        _push(x, 0)
        _push(x, sh - 1)
    for y in range(sh):
        _push(0, y)
        _push(sw - 1, y)
    while queue:
        x, y = queue.popleft()
        if x > 0:
            _push(x - 1, y)
        if x + 1 < sw:
            _push(x + 1, y)
        if y > 0:
            _push(x, y - 1)
        if y + 1 < sh:
            _push(x, y + 1)
    removed = sum(visited)
    fraction = removed / float(sw * sh)
    if fraction < 0.06 or fraction > 0.86:
        return None
    kept = 0
    checked = 0
    cx0, cx1 = int(sw * 0.28), int(sw * 0.72)
    cy0, cy1 = int(sh * 0.12), int(sh * 0.62)
    for y in range(cy0, cy1):
        row = y * sw
        for x in range(cx0, cx1):
            checked += 1
            if not visited[row + x]:
                kept += 1
    if not checked or kept / float(checked) < 0.22:
        return None
    mask = Image.new('L', (sw, sh), 255)
    mask_px = mask.load()
    for y in range(sh):
        row = y * sw
        for x in range(sw):
            if visited[row + x]:
                mask_px[x, y] = 0
    mask = mask.filter(ImageFilter.GaussianBlur(radius=1.1))
    if mask.size != (w, h):
        mask = mask.resize((w, h), Image.BILINEAR)
    rgba.putalpha(mask)
    return rgba


def _prepare_player(raw):
    im = _open_bytes(raw)
    if im is None:
        raise ValueError('player photograph could not be read')
    if _transparent_fraction(im.convert('RGBA')) > 0.04:
        return im.convert('RGBA'), True
    cutout = _studio_cutout(im)
    if cutout is not None:
        return cutout, True
    return im.convert('RGB'), False


def _trim_alpha(im, pad=8):
    """Crop away the empty border. Also returns the offset that was removed."""
    alpha = im.getchannel('A')
    bbox = alpha.getbbox()
    if not bbox:
        return im, (0, 0)
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(im.size[0], x1 + pad)
    y1 = min(im.size[1], y1 + pad)
    return im.crop((x0, y0, x1, y1)), (x0, y0)


# Horizontal band the main player photograph is allowed to occupy.
_PLAYER_ZONE = (96, 836)
# Panel for the washed-out second portrait in the upper right.
_ECHO_BOX = (676, 116, 1080, 612)


def _paint_echo(canvas, photo, face, theme):
    """The desaturated second portrait that fades into the night behind him."""
    box_w = _ECHO_BOX[2] - _ECHO_BOX[0]
    box_h = _ECHO_BOX[3] - _ECHO_BOX[1]
    head = _cover(photo, box_w, box_h, focus_y=0.12, face=face, head=0.62, drop=0.44)
    toned = _duotone(head, tuple(theme['night']), (214, 220, 230))
    fade = _edge_fade((box_w, box_h), left=150, right=70, top=90, bottom=190)
    toned.putalpha(fade.point(lambda value: int(value * 0.62)))
    canvas.alpha_composite(toned, (_ECHO_BOX[0], _ECHO_BOX[1]))


def _paint_player(canvas, spec, theme):
    photo, cutout = _prepare_player(spec.get('player_photo'))
    face = _find_face(spec, photo)
    _paint_echo(canvas, photo, face, theme)
    photo = ImageEnhance.Contrast(photo).enhance(1.1)
    shadow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse((110, 830, 780, 1050), fill=(0, 0, 0, 150))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(26)))
    zone_x0, zone_x1 = _PLAYER_ZONE
    if cutout:
        photo, (trim_x, _trim_y) = _trim_alpha(photo)
        pw, ph = photo.size
        top_limit, bottom = 206, 962
        max_w, max_h = 760, bottom - top_limit
        scale = min(max_w / float(pw), max_h / float(ph))
        photo = photo.resize((max(1, int(pw * scale)), max(1, int(ph * scale))), _RESAMPLE)
        y = max(top_limit, bottom - photo.size[1])
        if face:
            # Line the face up with the centre of the photo band rather than
            # the centre of whatever the cutout's bounding box happens to be.
            centre = (face[0] - trim_x + face[2] / 2.0) * scale
            x = int(round((zone_x0 + zone_x1) / 2.0 - centre))
        else:
            x = (zone_x1 - zone_x0 - photo.size[0]) // 2 + zone_x0
        x = max(zone_x0 - 40, min(x, zone_x1 - photo.size[0] + 40))
        canvas.alpha_composite(photo, (x, y))
        return
    framed = _cover(
        photo, 800, 790, focus_y=0.12, face=face, head=0.28, drop=0.30,
    ).convert('RGBA')
    framed.putalpha(_edge_fade(framed.size, left=60, right=190, bottom=110))
    canvas.alpha_composite(framed, (20, 186))


def _sport_font(size):
    """Wide heavy sports face for the player name and the Icon Player mark."""
    return _font('Montserrat-Bold.ttf', size, fallback='DejaVuSans-Bold.ttf')


def _faux_weight(size):
    """Extra stroke that takes the Bold weight up to the poster's display weight."""
    return max(1, int(round(size * 0.045)))


def _slanted_text(text, font, fill, lean=0.2, weight=0):
    """Oblique sports italic. Positive lean tips the tops of the letters to the right."""
    text = text or ''
    tw, th = _text_wh(font, text)
    try:
        ascent, descent = font.getmetrics()
        height = ascent + descent + 8
    except Exception:
        height = th + 10
    pad = 4 + int(weight)
    height += int(weight) * 2
    width = max(1, tw + pad * 2)
    straight = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    pen = ImageDraw.Draw(straight)
    if weight:
        pen.text((pad, 2 + weight), text, font=font, fill=fill,
                 stroke_width=int(weight), stroke_fill=fill)
    else:
        pen.text((pad, 2), text, font=font, fill=fill)
    # The shear pivots on the baseline, so a positive lean throws the top of
    # the letters to the right and needs the spare room on that side.
    shift = int(abs(lean) * height) + 6
    wide = Image.new('RGBA', (width + shift, height), (0, 0, 0, 0))
    wide.alpha_composite(straight, (shift if lean < 0 else 0, 0))
    affine = getattr(Image, 'AFFINE', None)
    if affine is None:
        affine = Image.Transform.AFFINE
    slanted = wide.transform(
        wide.size,
        affine,
        (1, lean, -lean * (height - 1), 0, 1, 0),
        resample=Image.BICUBIC,
    )
    bbox = slanted.getchannel('A').getbbox()
    if not bbox:
        return slanted
    return slanted.crop(bbox)


def _gradient_text(text, font, stops, lean=0.22, outline=None, outline_px=0, weight=None):
    """Slanted display text filled with a vertical gradient, optionally outlined."""
    if weight is None:
        weight = _faux_weight(getattr(font, 'size', 24))
    glyphs = _slanted_text(text, font, (255, 255, 255, 255), lean=lean, weight=weight)
    width, height = glyphs.size
    alpha = glyphs.getchannel('A')
    body = _vstops(width, height, stops).convert('RGBA')
    body.putalpha(alpha)
    if not outline or outline_px <= 0:
        return body
    pad = int(outline_px)
    grown = Image.new('L', (width + pad * 2, height + pad * 2), 0)
    grown.paste(alpha, (pad, pad))
    grown = grown.filter(ImageFilter.MaxFilter(pad * 2 + 1))
    edge = Image.new('RGBA', grown.size, outline)
    edge.putalpha(grown)
    edge.alpha_composite(body, (pad, pad))
    return edge


def _ink_wh(font, text):
    """Size of the drawn pixels, faux-bold stroke included, for tight stacking."""
    width, height = _text_wh(font, text or '')
    grow = _faux_weight(getattr(font, 'size', 24)) * 2
    return width + grow, height + grow


def _fit_display(text, budget, start=190, floor=22):
    """Largest display size whose sheared, weighted ink stays inside ``budget``."""
    size = int(start)
    while size > floor and _ink_wh(_sport_font(size), text)[0] * 1.06 > budget:
        size -= 2
    return size


def _line_step(font):
    """Distance from one baseline row to the next, including the font's own height."""
    try:
        ascent, descent = font.getmetrics()
        return ascent + descent + 4
    except Exception:
        return getattr(font, 'size', 24) + 6


def _name_lines(name):
    clean = ' '.join((name or 'PLAYER').upper().split()) or 'PLAYER'
    parts = clean.split()
    if len(parts) >= 2 and len(clean) > 10:
        return [' '.join(parts[:-1]), parts[-1]]
    return [clean]


def _paint_kicker(canvas, theme, seed, centre_y):
    """MEET OUR VALUABLE in dark caps on a gold brush stroke."""
    font = _font('Montserrat-Bold.ttf', 25)
    text_w, text_h = _text_wh(font, _SLOGAN_KICKER)
    tracking = 5
    span = text_w + tracking * (len(_SLOGAN_KICKER) - 1)
    band_w, band_h = span + 96, 62
    band_x = (W - band_w) // 2
    band_y = int(centre_y - band_h / 2)
    stroke = _hgradient(band_w, band_h, theme['gold_deep'], theme['gold']).convert('RGBA')
    shine = _hgradient(band_w, band_h, theme['amber'], (255, 232, 158)).convert('RGBA')
    stroke = Image.blend(stroke, shine, 0.5)
    stroke.putalpha(_brush_band(band_w, band_h, seed + 5))
    canvas.alpha_composite(stroke, (band_x, band_y))
    draw = ImageDraw.Draw(canvas)
    _draw_tracked(
        draw, (band_x + 48, band_y + (band_h - text_h) // 2 - 2),
        _SLOGAN_KICKER, font, (26, 18, 6), tracking,
    )
    return band_y + band_h


def _paint_headline(canvas, spec, theme, top):
    """The badge label as a wide chrome headline."""
    label = ' '.join((spec.get('badge_label') or 'ICON PLAYER').upper().split())
    size = _fit_display(label, W - 210, start=104)
    glyphs = _gradient_text(
        label, _sport_font(size), _SILVER,
        lean=0.2, outline=(10, 9, 6, 245), outline_px=4,
    )
    shade = Image.new('RGBA', glyphs.size, (0, 0, 0, 190))
    shade.putalpha(glyphs.getchannel('A').point(lambda value: int(value * 0.75)))
    x = (W - glyphs.size[0]) // 2
    canvas.alpha_composite(shade, (x + 3, top + 10))
    canvas.alpha_composite(glyphs, (x, top))
    return top + glyphs.size[1]


def _paint_script_name(canvas, spec, theme, seed, top):
    """The player's name in brush script, over a pair of brush strokes."""
    name = ' '.join((spec.get('player_name') or 'Player').split()).title()
    size = 102
    while size > 40:
        font = _script_font(size)
        if _text_wh(font, name)[0] <= W - 220:
            break
        size -= 2
    font = _script_font(size)
    glyphs = _gradient_text(
        name, font, _GOLD_METAL, lean=0.0, weight=0,
        outline=(14, 10, 4, 235), outline_px=3,
    )
    x = (W - glyphs.size[0]) // 2

    # Strokes ride above the ascenders and below the baseline, never through
    # the letters, so the gold script keeps its contrast.
    for offset, height, inset, alpha in (
        (0.02, 16, 120, 0.72),
        (0.84, 28, -46, 0.9),
    ):
        band_w = max(1, glyphs.size[0] - inset * 2)
        band = Image.new('RGBA', (band_w, height), theme['amber'] + (255,))
        band.putalpha(_brush_band(band_w, height, seed + 31 + height).point(
            lambda value: int(value * alpha)))
        canvas.alpha_composite(band, (max(0, x + inset), top + int(glyphs.size[1] * offset)))
    shade = Image.new('RGBA', glyphs.size, (0, 0, 0, 170))
    shade.putalpha(glyphs.getchannel('A').point(lambda value: int(value * 0.7)))
    canvas.alpha_composite(shade, (x + 3, top + 8))
    canvas.alpha_composite(glyphs, (x, top))
    return top + glyphs.size[1]


def _paint_name_block(canvas, spec, theme, seed):
    bottom = _paint_kicker(canvas, theme, seed, 800)
    bottom = _paint_headline(canvas, spec, theme, bottom + 4)
    bottom = _paint_script_name(canvas, spec, theme, seed, bottom + 6)
    meta = ' '.join((spec.get('player_meta') or '').split()).upper()
    if not meta:
        return
    font = _font('Montserrat-Bold.ttf', 18)
    tracking = 6
    span = _text_wh(font, meta)[0] + tracking * (len(meta) - 1)
    draw = ImageDraw.Draw(canvas)
    _draw_tracked(draw, ((W - span) // 2, bottom + 10), meta, font, theme['gold'], tracking)


def _paint_identity(canvas, spec, theme):
    """REPRESENTING team on the left, TEAM OWNER on the right, above the footer."""
    gold = theme['gold']
    owner_name = ' '.join((spec.get('owner_name') or '').split())
    owner_photo = _open_bytes(spec.get('owner_photo'))
    has_owner = bool(owner_name or owner_photo)
    team_name = (spec.get('team_name') or 'TEAM').strip()
    team_logo = _open_bytes(spec.get('team_logo'))
    top = 1104
    draw = ImageDraw.Draw(canvas)
    label_font = _font('Montserrat-Bold.ttf', 14)
    _draw_tracked(draw, (48, top), 'REPRESENTING', label_font, (206, 216, 232), 3)

    logo_box = 92
    logo_y = top + 26
    if team_logo is not None:
        _rounded_paste(
            canvas, team_logo,
            (48, logo_y, 48 + logo_box, logo_y + logo_box),
            14, theme['deep'], gold,
        )
        name_x = 48 + logo_box + 16
    else:
        name_x = 48
    name_max = (508 if has_owner else 980) - name_x
    name_font, name_lines = _fit_block(team_name.upper(), 'Oswald-Bold.ttf', name_max, 30, 17, 2)
    name_h = len(name_lines) * (name_font.size + 2)
    name_y = logo_y + max(0, (logo_box - name_h) // 2)
    for line in name_lines:
        draw.text((name_x, name_y), line, font=name_font, fill=WHITE)
        name_y += name_font.size + 2

    if not has_owner:
        return
    div_x = 566
    draw.line((div_x, top + 4, div_x, FOOTER_Y - 18), fill=gold + (130,), width=2)
    pill = 'TEAM OWNER'
    pill_font = _font('Montserrat-Bold.ttf', 13)
    pw, ph = _text_wh(pill_font, pill)
    pill_x, pill_y = div_x + 26, top - 4
    pill_w, pill_h = pw + 26, 26
    pill_img = _hgradient(pill_w, pill_h, theme['gold_deep'], gold).convert('RGBA')
    canvas.alpha_composite(pill_img, (pill_x, pill_y))
    draw.text(
        (pill_x + 13, pill_y + max(0, (pill_h - ph) // 2) - 1),
        pill, font=pill_font, fill=theme['ink'],
    )

    text_x = div_x + 26
    if owner_photo is not None:
        size = 86
        circled = _circle(owner_photo, size, face=_find_face(spec, owner_photo))
        ring = Image.new('RGBA', (size + 8, size + 8), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((0, 0, size + 7, size + 7), outline=gold + (255,), width=3)
        ox, oy = div_x + 26, top + 28
        canvas.alpha_composite(circled, (ox + 4, oy + 4))
        canvas.alpha_composite(ring, (ox, oy))
        text_x = ox + size + 18
    owner_max = W - text_x - 36
    owner_font, owner_lines = _fit_block(
        owner_name.upper() or 'TEAM OWNER', 'Oswald-Bold.ttf', owner_max, 28, 16, 2,
    )
    block_h = len(owner_lines) * (owner_font.size + 2)
    oy = top + 28 + max(0, (86 - block_h) // 2)
    for line in owner_lines:
        draw.text((text_x, oy), line, font=owner_font, fill=WHITE)
        oy += owner_font.size + 2


def _paint_footer(canvas, theme):
    ink = theme['ink']
    footer = Image.new('RGBA', (W, FOOTER_H), (255, 255, 255, 255))
    bar = Image.new('RGBA', (W, 4), theme['gold'] + (255,))
    canvas.alpha_composite(bar, (0, FOOTER_Y - 4))
    canvas.alpha_composite(footer, (0, FOOTER_Y))
    draw = ImageDraw.Draw(canvas)
    label_font = _font('Montserrat-Bold.ttf', 11)
    label = 'POWERED BY'
    lw, lh = _text_wh(label_font, label)
    draw.text((36, FOOTER_Y + (FOOTER_H - lh) // 2), label, font=label_font, fill=(90, 104, 128))
    logo = _brand_logo('#0d1e3a', 56, path=_LOGO_NAVY_SVG)
    logo_x = 36 + lw + 16
    if logo is not None:
        canvas.alpha_composite(logo, (logo_x, FOOTER_Y + (FOOTER_H - logo.size[1]) // 2))
        rule_x = logo_x + logo.size[0] + 22
    else:
        rule_x = logo_x
    draw.line((rule_x, FOOTER_Y + 28, rule_x, FOOTER_Y + FOOTER_H - 28), fill=theme['gold_deep'] + (255,), width=2)
    tag_font = _font('Montserrat-Bold.ttf', 15)
    tag_x = rule_x + 22
    tag_w = W - tag_x - 32
    _tag1 = 'THE ULTIMATE GLOBAL PLATFORM'
    _tag2 = 'FOR SPORTS AUCTIONS & TOURNAMENT MANAGEMENT'
    font, lines = _fit_block(
        _tag1 + ' ' + _tag2, 'Montserrat-Bold.ttf', tag_w, 15, 11, 2,
    )
    if len(lines) < 2:
        lines = [_tag1, _tag2]
        font = tag_font
        while font.size > 11 and (
            _text_wh(font, lines[0])[0] > tag_w or _text_wh(font, lines[1])[0] > tag_w
        ):
            font = _font('Montserrat-Bold.ttf', font.size - 1)
    block_h = len(lines) * (font.size + 4)
    ty = FOOTER_Y + (FOOTER_H - block_h) // 2
    for line in lines:
        draw.text((tag_x, ty), line, font=font, fill=ink)
        ty += font.size + 4
