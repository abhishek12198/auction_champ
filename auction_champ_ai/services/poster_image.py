# -*- coding: utf-8 -*-
"""Resize a poster for the vision call, and crop the logo box out of the original."""
import io

from PIL import Image, ImageOps

_MAX_EDGE = 1600
_MIN_LOGO_PX = 16


def prepare_model_image(raw):
    """Return JPEG bytes the vision model can read. Longest side is 1600px."""
    image = _open(raw)
    image = image.convert('RGB')
    image.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.LANCZOS)
    return _jpeg(image)


def crop_logo(raw, box):
    """Crop a logo box. Return JPEG bytes, or None when the box is unusable.

    The box is fractions of the image. A coordinate above 1 is a pixel on the
    image the model saw (longest side 1600), which is how the model sometimes
    writes a single edge such as y=186.
    """
    try:
        image = _open(raw).convert('RGB')
    except (OSError, ValueError):
        return None
    model = image.copy()
    model.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.LANCZOS)
    parsed = _box(box, model.size)
    if not parsed:
        return None
    x, y, width, height = parsed
    pixel_w, pixel_h = image.size
    left = int(round(x * pixel_w))
    top = int(round(y * pixel_h))
    right = int(round((x + width) * pixel_w))
    bottom = int(round((y + height) * pixel_h))
    left = max(0, min(left, pixel_w - 1))
    top = max(0, min(top, pixel_h - 1))
    right = max(left + 1, min(right, pixel_w))
    bottom = max(top + 1, min(bottom, pixel_h))
    if right - left < _MIN_LOGO_PX or bottom - top < _MIN_LOGO_PX:
        return None
    return _jpeg(image.crop((left, top, right, bottom)))


def _open(raw):
    if not raw:
        raise ValueError('empty image')
    image = Image.open(io.BytesIO(raw))
    image = ImageOps.exif_transpose(image)
    image.load()
    return image


def _jpeg(image):
    output = io.BytesIO()
    image.save(output, format='JPEG', quality=85, optimize=True)
    return output.getvalue()


def _box(box, size):
    if isinstance(box, (list, tuple)) and len(box) == 4:
        values = box
    elif isinstance(box, dict):
        values = (box.get('x'), box.get('y'), box.get('w', box.get('width')), box.get('h', box.get('height')))
    else:
        return None
    try:
        x, y, width, height = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    axis_w, axis_h = size
    x = _fraction(x, axis_w)
    y = _fraction(y, axis_h)
    width = _fraction(width, axis_w)
    height = _fraction(height, axis_h)
    if width <= 0 or height <= 0:
        return None
    # A box that covers the whole poster is the poster, not a logo.
    if width >= 0.85 and height >= 0.85:
        return None
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    width = min(width, 1.0 - x)
    height = min(height, 1.0 - y)
    if width <= 0.02 or height <= 0.02:
        return None
    return x, y, width, height


def _fraction(value, axis):
    """Return value as a fraction of one axis.

    0 to 1 is already a fraction. A larger number is a pixel on that axis
    when it fits, otherwise a 0-1000 coordinate.
    """
    if value <= 1:
        return value
    if value < 2:
        return 1.0
    if axis and value <= axis:
        return value / float(axis)
    if value <= 1000:
        return value / 1000.0
    if axis:
        return value / float(axis)
    return 1.0
