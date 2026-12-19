# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
#  CONFIDENTIAL & PROPRIETARY
#
#  This source code, including but not limited to its algorithms, business
#  logic, database structures, models, controllers, views, reports, templates,
#  APIs, documentation, and related materials, constitutes proprietary and
#  confidential information owned exclusively by AuctionChamp.
#
#  This software is protected by applicable copyright laws and international
#  intellectual property treaties. Unauthorized copying, reproduction,
#  modification, distribution, publication, sublicensing, reverse engineering,
#  decompilation, disassembly, disclosure, or use of this software, in whole
#  or in part, is strictly prohibited without the prior written permission of
#  AuctionChamp.
#
#  This software is licensed, not sold. Possession of the source code does not
#  grant any right to copy, modify, redistribute, or create derivative works
#  except as expressly permitted under a valid written license agreement with
#  AuctionChamp.
#
#  Any unauthorized use may result in civil and criminal penalties under
#  applicable intellectual property and copyright laws.
#
#  Company  : AuctionChamp
#  Website  : www.auctionchamp.live
#  Email    : auctionchamp.live@gmail.com
#
#  © 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################

import base64
import logging
from io import BytesIO

from odoo import api, models
from odoo.tools.image import image_process

_logger = logging.getLogger(__name__)

_DEFAULT_QUALITY = 80
_DEFAULT_FORMAT = 'JPEG'
# Skip Pillow work when the upload is already within the target box and small.
_SKIP_RECOMPRESS_MAX_BYTES = 450 * 1024


class ImageCompressMixin(models.AbstractModel):
    """Mixin that auto-compresses Binary image fields on every create/write.

    How to use
    ----------
    1. Add ``'auction.image.compress.mixin'`` to the model's ``_inherit``.
    2. Declare ``_compressible_image_fields`` as a dict mapping each Binary
       field name to a compression spec tuple:

         - ``(max_w, max_h)``                        → quality=80, JPEG
         - ``(max_w, max_h, quality)``                → JPEG
         - ``(max_w, max_h, quality, output_format)`` → full control
           Use ``output_format='PNG'`` for QR codes (lossless, sharp edges).

    The mixin plugs into the existing ``super()`` chain so it works
    transparently alongside any existing ``create``/``write`` overrides.

    Example::

        class AuctionTeam(models.Model):
            _name = 'auction.team'
            _inherit = ['auction.image.compress.mixin']

            _compressible_image_fields = {
                'logo': (400, 400),
            }
    """
    _name = 'auction.image.compress.mixin'
    _description = 'Auto Image Compression Mixin'

    # Subclasses override this. Keys = field names, values = spec tuples.
    _compressible_image_fields = {}

    @staticmethod
    def _image_already_within_limits(raw, max_w, max_h):
        """True when raw image fits the box and is small enough to keep as-is."""
        try:
            from PIL import Image
            data = base64.b64decode(raw) if isinstance(raw, (str, bytes)) else raw
            if not data or len(data) > _SKIP_RECOMPRESS_MAX_BYTES:
                return False
            with Image.open(BytesIO(data)) as im:
                w, h = im.size
            return w <= max_w and h <= max_h
        except Exception:
            return False

    def _compress_image_vals(self, vals):
        """Return *vals* with all declared image fields compressed in-place."""
        for field, spec in self._compressible_image_fields.items():
            raw = vals.get(field)
            if not raw:
                continue
            max_w = spec[0]
            max_h = spec[1]
            quality = spec[2] if len(spec) > 2 else _DEFAULT_QUALITY
            fmt = spec[3] if len(spec) > 3 else _DEFAULT_FORMAT
            if self._image_already_within_limits(raw, max_w, max_h):
                continue
            try:
                vals[field] = image_process(
                    raw,
                    size=(max_w, max_h),
                    quality=quality,
                    output_format=fmt,
                )
            except Exception:
                _logger.warning(
                    'ImageCompressMixin: could not compress field "%s" on model "%s" — storing original.',
                    field, self._name,
                )
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._compress_image_vals(v) for v in vals_list])

    def write(self, vals):
        return super().write(self._compress_image_vals(vals))
