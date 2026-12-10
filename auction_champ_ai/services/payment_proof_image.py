# -*- coding: utf-8 -*-
"""Shrink a payment screenshot for the vision call."""
import io

from PIL import Image, ImageOps

_MAX_EDGE = 1280
_MAX_BYTES = 5 * 1024 * 1024


def prepare_payment_image(raw):
    """Return JPEG bytes the vision model can read. Longest side is 1280px."""
    if not raw:
        raise ValueError('empty image')
    if len(raw) > _MAX_BYTES:
        raise ValueError('image too large')
    image = Image.open(io.BytesIO(raw))
    image = ImageOps.exif_transpose(image)
    image.load()
    image = image.convert('RGB')
    image.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.LANCZOS)
    output = io.BytesIO()
    image.save(output, format='JPEG', quality=82, optimize=True)
    return output.getvalue()
