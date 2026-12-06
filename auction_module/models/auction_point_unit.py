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
#  Company  : AuctionChamp
#  Website  : www.auctionchamp.live
#  Email    : auctionchamp.live@gmail.com
#
#  © 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################

from odoo import api, fields, models


class AuctionPointUnit(models.Model):
    _name = 'auction.point.unit'
    _description = 'Auction Point / Value Unit'
    _order = 'sequence, name'

    name = fields.Char(
        string='Unit Name',
        required=True,
        help='Label used in headers and reports (e.g. Points, Rupees).',
    )
    symbol = fields.Char(
        string='Symbol / Sign',
        required=True,
        help='Shown next to numeric values on screens (e.g. PTS, ₹, $, Rs).',
    )
    report_symbol = fields.Char(
        string='PDF / Report Symbol',
        help='Optional symbol used in printed PDFs. Use this when the screen '
             'symbol (e.g. ₹) does not render in PDF fonts. '
             'Leave empty to auto-map ₹ → Rs. and keep other symbols as-is.',
    )
    position = fields.Selection(
        [
            ('before', 'Before value'),
            ('after', 'After value'),
        ],
        string='Symbol Position',
        required=True,
        default='after',
        help='Whether the symbol/sign appears before or after the numeric value.',
    )
    with_space = fields.Boolean(
        string='Space Between',
        default=True,
        help='Insert a space between the symbol and the number. '
             'Usually on for PTS (1000 PTS), off for currency signs (₹1000).',
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    def _pdf_safe_symbol(self, symbol=None):
        """Symbol used in PDF reports (optional report_symbol override)."""
        self.ensure_one()
        if self.report_symbol:
            return self.report_symbol
        return symbol if symbol is not None else (self.symbol or '')

    @staticmethod
    def _as_html_entities(text):
        """Encode non-ASCII chars as numeric HTML entities.

        Prevents UTF-8 mojibake (e.g. ₹ → â‚¹) when wkhtmltopdf / an
        intermediate layer mis-handles document encoding.
        """
        parts = []
        for ch in text or '':
            code = ord(ch)
            if code < 128:
                # Escape HTML-significant ASCII just in case
                if ch == '&':
                    parts.append('&amp;')
                elif ch == '<':
                    parts.append('&lt;')
                elif ch == '>':
                    parts.append('&gt;')
                else:
                    parts.append(ch)
            else:
                parts.append('&#%d;' % code)
        return ''.join(parts)

    def format_value(self, amount, use_locale=True, for_pdf=False):
        """Return a display string for ``amount`` using this unit."""
        self.ensure_one()
        from markupsafe import Markup
        try:
            num = int(amount or 0)
        except (TypeError, ValueError):
            num = 0
        num_str = '{:,}'.format(num) if use_locale else str(num)
        sep = ' ' if self.with_space else ''
        symbol = self._pdf_safe_symbol() if for_pdf else (self.symbol or '')
        if for_pdf:
            # Entity-encode symbol so ₹ survives PDF HTML encoding pipelines.
            symbol = self._as_html_entities(symbol)
            if self.position == 'before':
                return Markup('%s%s%s' % (symbol, sep, num_str))
            return Markup('%s%s%s' % (num_str, sep, symbol))
        if self.position == 'before':
            return '%s%s%s' % (symbol, sep, num_str)
        return '%s%s%s' % (num_str, sep, symbol)

    @api.model
    def report_unicode_font_css(self):
        """CSS embedding DejaVu Sans so ₹ / Unicode unit signs render in PDF."""
        import base64
        from markupsafe import Markup
        from odoo.modules.module import get_resource_path

        chunks = []
        for fname, weight in (
            ('DejaVuSans.ttf', 'normal'),
            ('DejaVuSans-Bold.ttf', 'bold'),
        ):
            path = get_resource_path('auction_module', 'static', 'fonts', fname)
            if not path:
                continue
            with open(path, 'rb') as font_file:
                b64 = base64.b64encode(font_file.read()).decode('ascii')
            chunks.append(
                "@font-face{"
                "font-family:'AuctionUnitFont';"
                "src:url(data:font/truetype;charset=utf-8;base64,%s) format('truetype');"
                "font-weight:%s;font-style:normal;}"
                % (b64, weight)
            )
        chunks.append(
            ".ac-unit-val{font-family:'AuctionUnitFont','DejaVu Sans',sans-serif !important;}"
        )
        return Markup(''.join(chunks))

    @api.model
    def report_roster_display_font_css(self):
        """Embed athletic roster fonts for wkhtmltopdf (no network fetch)."""
        import base64
        import os
        from markupsafe import Markup

        font_dir = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'assets', 'fonts',
        )
        # (css family, file, weight)
        faces = (
            ('Teko', 'Teko-ExtraBold.ttf', '800'),
            ('Bebas Neue', 'BebasNeue-Regular.ttf', '400'),
            ('Russo One', 'RussoOne-Regular.ttf', '400'),
            ('Oxanium', 'Oxanium-Bold.ttf', '700'),
            ('Orbitron', 'Orbitron-SemiBold.ttf', '600'),
            ('Rajdhani', 'Rajdhani-Medium.ttf', '500'),
            ('Rajdhani', 'Rajdhani-Bold.ttf', '700'),
        )
        chunks = []
        for family, filename, weight in faces:
            path = os.path.join(font_dir, filename)
            try:
                with open(path, 'rb') as font_file:
                    b64 = base64.b64encode(font_file.read()).decode('ascii')
            except Exception:
                continue
            chunks.append(
                "@font-face{font-family:'%s';"
                "src:url(data:font/truetype;charset=utf-8;base64,%s) format('truetype');"
                "font-weight:%s;font-style:normal;}"
                % (family, b64, weight)
            )
        chunks.append(
            ".ac-f-teko{font-family:'Teko',Arial,Helvetica,sans-serif !important;font-weight:800 !important;}"
            ".ac-f-bebas{font-family:'Bebas Neue',Arial,Helvetica,sans-serif !important;font-weight:400 !important;}"
            ".ac-f-russo{font-family:'Russo One',Arial,Helvetica,sans-serif !important;font-weight:400 !important;}"
            ".ac-f-oxanium{font-family:'Oxanium',Arial,Helvetica,sans-serif !important;font-weight:700 !important;}"
            ".ac-f-orbitron{font-family:'Orbitron',Arial,Helvetica,sans-serif !important;font-weight:600 !important;}"
            ".ac-f-rajdhani{font-family:'Rajdhani',Arial,Helvetica,sans-serif !important;font-weight:500 !important;}"
            ".ac-f-rajdhani-b{font-family:'Rajdhani',Arial,Helvetica,sans-serif !important;font-weight:700 !important;}"
            ".ac-tour-title{font-family:'Teko','Bebas Neue',Arial,Helvetica,sans-serif !important;"
            "font-weight:800 !important;text-transform:uppercase;letter-spacing:1.5px;line-height:0.95;}"
            ".ac-ribbon-txt{font-family:'Russo One',Arial,Helvetica,sans-serif !important;"
            "text-transform:uppercase;letter-spacing:1.4px;}"
            ".ac-team-name{font-family:'Oxanium',Arial,Helvetica,sans-serif !important;"
            "font-weight:700 !important;text-transform:uppercase;letter-spacing:0.6px;}"
            ".ac-stat-num{font-family:'Orbitron',Arial,Helvetica,sans-serif !important;"
            "font-weight:600 !important;text-transform:uppercase;}"
            ".ac-meta{font-family:'Rajdhani',Arial,Helvetica,sans-serif !important;"
            "font-weight:700 !important;text-transform:uppercase;letter-spacing:1.2px;}"
        )
        return Markup(''.join(chunks))

    @api.model
    def report_sport_banner_label(self, sport):
        """Category line label for the roster masthead (no ORM)."""
        return {
            'cricket': 'CRICKET TOURNAMENT',
            'football': 'FOOTBALL TOURNAMENT',
            'kabaddi': 'KABADDI TOURNAMENT',
            'badminton': 'BADMINTON TOURNAMENT',
        }.get((sport or 'cricket'), 'TOURNAMENT')

    @api.model
    def report_mast_logo_matte(self, primary='#4B0BAA', primary_dark='#25005C'):
        """Hex colour matching the left mast wash (where the tournament logo sits)."""
        try:
            import base64
            import io
            import re
            from PIL import Image
            uri = self.report_header_mast_bg(primary, primary_dark)
            m = re.match(r'data:image/\w+;base64,(.+)', str(uri or ''), re.S)
            if not m:
                return primary
            im = Image.open(io.BytesIO(base64.b64decode(m.group(1)))).convert('RGB')
            # Sample left third, vertically centred — logo cell lands here
            x = max(1, im.width // 8)
            y = im.height // 2
            r, g, b = im.getpixel((x, y))[:3]
            return '#%02X%02X%02X' % (r, g, b)
        except Exception:
            return primary

    @api.model
    def report_crisp_logo_data_uri(self, binary, size=480, primary=None, primary_dark=None):
        """High-clarity logo PNG for PDF masthead (full Binary, not logo_card).

        Preserves aspect. Avoids heavy upscales (invented pixels look clumsy).
        Near-white upload backdrops are keyed onto the mast wash colour so the
        logo sits flush on the header. Opaque RGB — wkhtmltopdf-safe.
        """
        import base64
        import io
        from markupsafe import Markup
        if not binary:
            return Markup('')
        try:
            from odoo.tools.image import base64_to_image
            from PIL import Image
            import numpy as np
            matte = None
            if primary:
                matte = self.report_mast_logo_matte(primary, primary_dark or primary)
            im = base64_to_image(binary)
            mr, mg, mb = self._report_hex_rgb(matte, (255, 255, 255))
            if im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info):
                im = im.convert('RGBA')
                flat = Image.new('RGBA', im.size, (mr, mg, mb, 255))
                flat.paste(im, (0, 0), im)
                im = flat.convert('RGB')
            else:
                im = im.convert('RGB')
            # Key near-white JPEG backdrops onto mast colour (soft edge)
            if matte:
                arr = np.asarray(im).astype(np.float32)
                mx = arr.max(axis=2)
                mn = arr.min(axis=2)
                sat = mx - mn
                t = np.clip((mx - 228.0) / 24.0, 0.0, 1.0)
                t = t * np.clip((22.0 - sat) / 22.0, 0.0, 1.0)
                t = t[..., None]
                matte_arr = np.array([mr, mg, mb], dtype=np.float32)
                arr = arr * (1.0 - t) + matte_arr * t
                im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), 'RGB')
            # ~2× on-page box; never invent more than ~1.35× from tiny sources
            target = max(int(size or 480), 400)
            w, h = im.size
            longest = max(w, h) or 1
            if longest < target:
                scale = min(target / float(longest), 1.35)
                if scale > 1.02:
                    im = im.resize(
                        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                        Image.LANCZOS,
                    )
            elif longest > target * 2:
                scale = (target * 2) / float(longest)
                im = im.resize(
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    Image.LANCZOS,
                )
            buf = io.BytesIO()
            im.save(buf, format='PNG', optimize=True, compress_level=3)
            return Markup(
                'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
            )
        except Exception:
            try:
                from odoo.tools.image import image_data_uri
                return Markup(image_data_uri(binary) or '')
            except Exception:
                return Markup('')

    @api.model
    def _report_hex_rgb(self, value, fallback=(37, 0, 92)):
        raw = (value or '').lstrip('#')
        if len(raw) == 3:
            raw = ''.join(c * 2 for c in raw)
        try:
            return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))
        except Exception:
            return fallback

    @api.model
    def _report_blend(self, c1, c2, t):
        return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))

    @api.model
    def report_header_mast_bg(self, primary='#4B0BAA', primary_dark='#25005C', electric=None):
        """Dark themed masthead wash (PNG) — gradient + soft glow, no stripes.

        Matches the reference clean purple field: smooth theme gradient and a
        gentle centre glow only. Harsh diagonal speed-line stripes are omitted
        so print stays readable and the hero graphic is not washed out.
        """
        import base64
        import io
        from markupsafe import Markup
        from PIL import Image, ImageDraw, ImageFilter

        deep = self._report_hex_rgb(primary_dark, (37, 0, 92))
        mid = self._report_hex_rgb(primary, (75, 11, 170))
        if electric:
            elec = self._report_hex_rgb(electric, (112, 23, 232))
        else:
            elec = self._report_blend(mid, (255, 255, 255), 0.28)
        W, H = 1200, 220
        img = Image.new('RGB', (W, H), deep)
        draw = ImageDraw.Draw(img)
        # smooth vertical theme gradient
        for y in range(H):
            t = y / float(H - 1)
            col = self._report_blend(deep, mid, 0.25 + t * 0.45)
            draw.line([(0, y), (W, y)], fill=col)
        # soft stadium / centre glow only (no stripe overlay)
        glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow)
        gdraw.ellipse((int(W * 0.22), -40, int(W * 0.78), int(H * 0.95)), fill=elec + (70,))
        gdraw.ellipse((-60, -50, 280, 140), fill=mid + (40,))
        gdraw.ellipse((W - 300, -40, W + 60, 150), fill=elec + (35,))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=28))
        img = Image.alpha_composite(img.convert('RGBA'), glow)
        draw = ImageDraw.Draw(img, 'RGBA')
        # thin metallic edges only
        draw.rectangle((0, 0, W - 1, 2), fill=(217, 217, 229, 150))
        draw.rectangle((0, H - 3, W - 1, H - 1), fill=(245, 197, 66, 110))
        buf = io.BytesIO()
        img.convert('RGB').save(buf, format='PNG', optimize=True)
        return Markup(
            'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        )

    @api.model
    def report_header_title_png(self, text, fill='#FFFFFF', outline='#F5C542', max_width=560):
        """Bright metallic slanted tournament title (Teko/Bebas) as PNG data URI.

        Reference look: silver→white vertical fill, gold outer rim, soft glow —
        so the name stays vivid on dark theme mastheads.
        """
        import base64
        import io
        import os
        from markupsafe import Markup
        from PIL import Image, ImageDraw, ImageFont, ImageFilter

        label = ' '.join((text or '').upper().split())
        if not label:
            return Markup('')
        font_dir = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'assets', 'fonts',
        )
        # Short punchy names → Bebas (reference "KCL S1"); longer → Teko ExtraBold
        if len(label) <= 14:
            font_path = os.path.join(font_dir, 'BebasNeue-Regular.ttf')
            size = 78
        elif len(label) <= 28:
            font_path = os.path.join(font_dir, 'Teko-ExtraBold.ttf')
            size = 58
        else:
            font_path = os.path.join(font_dir, 'Teko-ExtraBold.ttf')
            size = 42
        try:
            font = ImageFont.truetype(font_path, size)
        except Exception:
            font = ImageFont.load_default()

        tmp = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        while size >= 22:
            try:
                font = ImageFont.truetype(font_path, size)
            except Exception:
                break
            bbox = td.textbbox((0, 0), label, font=font)
            if (bbox[2] - bbox[0]) <= max_width - 24:
                break
            size -= 2
        bbox = td.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        pad_x, pad_y = 22, 14
        W = tw + pad_x * 2 + 36
        H = th + pad_y * 2 + 20
        x, y = pad_x - bbox[0], pad_y - bbox[1] + 2
        canvas = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        # High-contrast athletic title (reference): pure bright white fill,
        # thick dark outline so it pops on any theme mast (incl. gold).
        dark = (20, 12, 8)
        white = (255, 255, 255)
        gold = self._report_hex_rgb(outline, (245, 197, 66))
        # Soft white glow behind
        glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow)
        for dx, dy in ((-4, 0), (4, 0), (0, -4), (0, 4), (-3, -3), (3, 3), (-3, 3), (3, -3)):
            gdraw.text((x + dx, y + dy), label, font=font, fill=(255, 255, 255, 70))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=3))
        canvas = Image.alpha_composite(glow, canvas)
        draw = ImageDraw.Draw(canvas)
        # Thick dark outline (3px)
        for dx in range(-3, 4):
            for dy in range(-3, 4):
                if dx * dx + dy * dy <= 10:
                    draw.text((x + dx, y + dy), label, font=font, fill=dark + (255,))
        # Thin gold accent ring
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
            draw.text((x + dx, y + dy), label, font=font, fill=gold + (255,))
        # Pure bright white body
        draw.text((x, y), label, font=font, fill=white + (255,))
        # forward athletic slant
        lean = 0.18
        w, h = canvas.size
        canvas = canvas.transform(
            (w + int(h * lean), h),
            Image.AFFINE,
            (1, lean, -int(h * lean), 0, 1, 0),
            resample=Image.BICUBIC,
        )
        buf = io.BytesIO()
        canvas.save(buf, format='PNG', optimize=True)
        return Markup(
            'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        )

    @api.model
    def report_category_bar_png(self, text, ink='#12031F', bar='#FFFFFF', max_width=480):
        """Bright white slanted category/location bar (high-contrast Rajdhani)."""
        import base64
        import io
        import os
        from markupsafe import Markup
        from PIL import Image, ImageDraw, ImageFont

        label = ' '.join((text or '').upper().split())
        if not label:
            return Markup('')
        font_dir = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'assets', 'fonts',
        )
        font_path = os.path.join(font_dir, 'Rajdhani-Bold.ttf')
        size = 24
        try:
            font = ImageFont.truetype(font_path, size)
        except Exception:
            font = ImageFont.load_default()
        tmp = ImageDraw.Draw(Image.new('RGB', (8, 8)))
        while size >= 14:
            try:
                font = ImageFont.truetype(font_path, size)
            except Exception:
                break
            bb = tmp.textbbox((0, 0), label, font=font)
            if (bb[2] - bb[0]) <= max_width - 70:
                break
            size -= 1
        bb = tmp.textbbox((0, 0), label, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        H = max(36, th + 16)
        W = min(max_width, tw + 78)
        skew = 18
        img = Image.new('RGBA', (W + skew + 10, H + 8), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # Force bright bar + near-black ink for punch (reference look)
        bar_rgb = (255, 255, 255)
        ink_rgb = self._report_hex_rgb(ink, (18, 3, 31))
        # Prefer deep ink; if theme ink is light, force near-black
        if sum(ink_rgb) > 420:
            ink_rgb = (18, 8, 28)
        gold = (245, 197, 66)
        pts = [
            (skew, 3),
            (W + skew - 4, 3),
            (W - 4, H + 1),
            (4, H + 1),
        ]
        # Gold rim then bright white fill
        draw.polygon([(p[0] - 1, p[1] - 1) for p in pts], fill=gold + (255,))
        draw.polygon(pts, fill=bar_rgb + (255,))
        # subtle top highlight stripe
        draw.line([(skew + 6, 5), (W + skew - 12, 5)], fill=(255, 255, 255, 255), width=2)
        # trailing speed ticks in gold
        for i, oy in enumerate((8, 16, 24)):
            if oy + 4 < H:
                x1 = W + skew - 14 - i * 4
                draw.line([(x1, oy), (W + skew - 1, oy + 3)], fill=gold + (255,), width=2)
        tx = skew + 24 - bb[0]
        ty = (H - th) // 2 - bb[1] + 1
        draw.text((tx, ty), label, font=font, fill=ink_rgb + (255,))
        buf = io.BytesIO()
        img.save(buf, format='PNG', optimize=True)
        return Markup(
            'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        )

    @api.model
    def report_team_strip_bg(self, primary='#4B0BAA', primary_dark='#25005C'):
        """Angular team-info strip with silver edge and gold diagonal guides."""
        import base64
        import io
        from markupsafe import Markup
        from PIL import Image, ImageDraw

        deep = self._report_hex_rgb(primary_dark, (37, 0, 92))
        mid = self._report_hex_rgb(primary, (75, 11, 170))
        W, H = 1200, 92
        img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # slanted ends (~18px)
        cut = 22
        body = [
            (cut, 4),
            (W - 4, 4),
            (W - cut, H - 4),
            (4, H - 4),
        ]
        # fill gradient simulation
        mask = Image.new('L', (W, H), 0)
        ImageDraw.Draw(mask).polygon(body, fill=255)
        grad = Image.new('RGB', (W, H), deep)
        gdraw = ImageDraw.Draw(grad)
        for y in range(H):
            col = self._report_blend(deep, mid, y / float(max(H - 1, 1)) * 0.55)
            gdraw.line([(0, y), (W, y)], fill=col)
        img.paste(grad, (0, 0), mask)
        draw = ImageDraw.Draw(img)
        # silver border
        draw.line(body + [body[0]], fill=(217, 217, 229, 220), width=2)
        # gold diagonal separators at ~42% and ~70%
        gold = (245, 197, 66, 230)
        for x in (int(W * 0.42), int(W * 0.70)):
            draw.line([(x + 10, 10), (x - 6, H - 10)], fill=gold, width=3)
        buf = io.BytesIO()
        img.save(buf, format='PNG', optimize=True)
        return Markup(
            'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        )

    @api.model
    def report_champ_ribbon_svg(self, light='#FFE9A0', gold='#F5C542', dark='#C4921A'):
        """Metallic championship ribbon (gold) for TEAM SQUAD ROSTER."""
        return self.report_ribbon_svg(light=light, gold=gold, dark=dark)

    # ------------------------------------------------------------------
    #  Premium PDF iconography
    # ------------------------------------------------------------------
    # Single-colour SVG glyphs embedded as data URIs. wkhtmltopdf (Qt WebKit)
    # renders inline SVG <img> reliably, which lets the roster use real icons
    # without any web font or network fetch. Colours are injected so every
    # icon follows the active tournament theme.
    _PDF_ICON_PATHS = {
        'phone': "M6.62 10.79c1.44 2.83 3.76 5.14 6.59 6.59l2.2-2.2c.27-.27.67-.36 1.02-.24 "
                 "1.12.37 2.33.57 3.57.57.55 0 1 .45 1 1V20c0 .55-.45 1-1 1-9.39 0-17-7.61-17-17 "
                 "0-.55.45-1 1-1h3.5c.55 0 1 .45 1 1 0 1.25.2 2.45.57 3.57.11.35.03.74-.25 1.02l-2.2 2.2z",
        'owner': "M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 "
                 "1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z",
        'star': "M12 17.27l6.18 3.73-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z",
        'squad': "M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5c-1.66 0-3 1.34-3 3s1.34 3 3 3zm-8 "
                 "0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5C6.34 5 5 6.34 5 8s1.34 3 3 3zm0 2c-2.33 "
                 "0-7 1.17-7 3.5V19h14v-2.5c0-2.33-4.67-3.5-7-3.5zm8 0c-.29 0-.62.02-.97.05 1.16.84 "
                 "1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5z",
        'coins': "M12 3C7.58 3 4 4.34 4 6s3.58 3 8 3 8-1.34 8-3-3.58-3-8-3zM4 8.5V11c0 1.66 3.58 "
                 "3 8 3s8-1.34 8-3V8.5c0 1.66-3.58 3-8 3s-8-1.34-8-3zm0 4.5v2.5c0 1.66 3.58 3 8 "
                 "3s8-1.34 8-3V13c0 1.66-3.58 3-8 3s-8-1.34-8-3z",
        'wallet': "M21 7.5h-1v-1A2.5 2.5 0 0017.5 4H5a2 2 0 00-2 2v12a2 2 0 002 2h13a2 2 0 002-2v-1h1a1 "
                  "1 0 001-1V8.5a1 1 0 00-1-1zM18 15.5h-4a2 2 0 010-4h4v4zM5 6h12.5a.5.5 0 01.5.5v1h-4a4 "
                  "4 0 000 8h4v1H5V6z",
        'pie': "M12.5 2v9.5H22c0-5.25-4.25-9.5-9.5-9.5zm-1.5 1.05A9.5 9.5 0 002.5 12.5 9.5 9.5 0 "
               "0012 22a9.5 9.5 0 009.45-8.5H11V3.05z",
        'target': "M12 2a10 10 0 100 20 10 10 0 000-20zm0 3a7 7 0 110 14 7 7 0 010-14zm0 3a4 4 0 "
                  "100 8 4 4 0 000-8zm0 2.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3z",
        'pin': "M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 "
               "9.5a2.5 2.5 0 110-5 2.5 2.5 0 010 5z",
        'bat': "M19.07 4.93a3.5 3.5 0 00-4.95 0l-9.2 9.19 4.95 4.95 9.2-9.19a3.5 3.5 0 000-4.95zM3.4 "
               "16.6l-1.06 1.06a1.5 1.5 0 000 2.12l.88.88a1.5 1.5 0 002.12 0l1.06-1.06-3-3z",
        'ball': "M12 2a10 10 0 100 20 10 10 0 000-20zm0 2c.37 0 .73.03 1.08.08-.5 1.2-.78 2.5-.78 "
                "3.87 0 .9.12 1.77.35 2.6-1.1.5-2.08 1.2-2.9 2.08A6 6 0 0112 4zm-5.66 9.2a8 8 0 "
                "01.86-6.3A8.1 8.1 0 008 10c0 1.07.18 2.1.5 3.05-.78.17-1.52.43-2.16.77-.01-.2 0-.41 "
                "0-.62zm1.1 2.3c.5-.27 1.05-.48 1.64-.63A8.05 8.05 0 0012 20a8 8 0 01-4.56-2.5z",
        'allrounder': "M13.5 5.5a2 2 0 100-4 2 2 0 000 4zm4.3 4.2l-2.3-1.2-.9-1.5c-.35-.6-1-.95-1.7-.95-.27 "
                      "0-.53.06-.78.17L7 7.9v4.1h2V9.2l1.8-.72-1.5 7.52-4.5-.9-.4 1.96 6.5 1.3 1.1-5.26 "
                      "2.1 2V21h2v-6.3l-2.1-2 .6-2.9c.9 1.1 2.2 1.9 3.7 2.1V9.9c-1-.1-1.9-.6-2.5-1.4z",
        # football goalkeeper (open hand / glove)
        'gloves': "M23 5.5V20c0 2.2-1.8 4-4 4h-7.3c-1.08 0-2.1-.43-2.85-1.19L1 14.83s1.26-1.23 1.3-1.25c.22-.19.49-.29.79-.29.22 "
                  "0 .42.06.6.16.04.01 4.31 2.46 4.31 2.46V4c0-.83.67-1.5 1.5-1.5S11 3.17 11 4v7h1V1.5c0-.83.67-1.5 "
                  "1.5-1.5S15 .67 15 1.5V11h1V2.5c0-.83.67-1.5 1.5-1.5s1.5.67 1.5 1.5V11h1V5.5c0-.83.67-1.5 1.5-1.5s1.5.67 1.5 1.5z",
        # defender (shield)
        'shield': "M12 1L3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4z",
        # midfielder / kabaddi raider (running figure)
        'run': "M13.49 5.48c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zm-3.6 13.9l1-4.4 2.1 2v6h2v-7.5l-2.1-2 "
               ".6-3c1.3 1.5 3.3 2.5 5.5 2.5v-2c-1.9 0-3.5-1-4.3-2.4l-1-1.6c-.4-.6-1-1-1.7-1-.3 0-.5.1-.8.1l-5.2 "
               "2.2v4.7h2v-3.4l1.8-.7-1.6 8.1-4.9-1-.4 2 7 1.4z",
        # badminton (shuttlecock)
        'shuttle': "M12 2a3 3 0 00-3 3c0 .5.13.97.35 1.38L4.6 11.1a1.5 1.5 0 102.12 2.12l4.72-4.72c.41.22.88.35 "
                   "1.38.35a3 3 0 100-6zm0 2a1 1 0 110 2 1 1 0 010-2zM6 14l-2.3 2.3a2 2 0 102.83 2.83L8.8 "
                   "16.84 6 14z",
    }

    # Role / position badge colours and icon per semantic key. Keeps the roster
    # PDF badge styling in one place so every sport renders consistently.
    _ROLE_PALETTE = {
        # cricket
        'bat':      {'fg': '#1D4E89', 'bg': '#E7F0FB', 'icon': 'bat'},
        'bowl':     {'fg': '#C0392B', 'bg': '#FDECEC', 'icon': 'ball'},
        'all':      {'fg': '#6D28D9', 'bg': '#F3E8FF', 'icon': 'allrounder'},
        'keeper':   {'fg': '#0F766E', 'bg': '#E0F2F1', 'icon': 'gloves'},
        # football
        'gk':       {'fg': '#0F766E', 'bg': '#E0F2F1', 'icon': 'gloves'},
        'def':      {'fg': '#1D4E89', 'bg': '#E7F0FB', 'icon': 'shield'},
        'mid':      {'fg': '#B45309', 'bg': '#FEF3C7', 'icon': 'run'},
        'fwd':      {'fg': '#C0392B', 'bg': '#FDECEC', 'icon': 'target'},
        # kabaddi
        'raider':   {'fg': '#C0392B', 'bg': '#FDECEC', 'icon': 'run'},
        'defender': {'fg': '#1D4E89', 'bg': '#E7F0FB', 'icon': 'shield'},
        'kall':     {'fg': '#6D28D9', 'bg': '#F3E8FF', 'icon': 'allrounder'},
        # badminton
        'singles':  {'fg': '#1D4E89', 'bg': '#E7F0FB', 'icon': 'shuttle'},
        'doubles':  {'fg': '#6D28D9', 'bg': '#F3E8FF', 'icon': 'shuttle'},
        'mixed':    {'fg': '#0F766E', 'bg': '#E0F2F1', 'icon': 'shuttle'},
        'default':  {'fg': '#334155', 'bg': '#EEF2F7', 'icon': ''},
    }

    @api.model
    def report_ribbon_svg(self, light='#F6E6A8', gold='#D9B24C', dark='#B8862B'):
        """Folded award-ribbon banner (gold) as a stretchable SVG data URI.

        Rendered behind the section title so it matches the reference roster's
        'TEAM SQUAD ROSTER' banner. preserveAspectRatio=none lets it stretch to
        the container width; the text is overlaid in HTML on top.
        """
        import base64
        from markupsafe import Markup
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 300 46' preserveAspectRatio='none'>"
            "<defs><linearGradient id='rg' x1='0' y1='0' x2='0' y2='1'>"
            "<stop offset='0' stop-color='%s'/><stop offset='0.5' stop-color='%s'/>"
            "<stop offset='1' stop-color='%s'/></linearGradient></defs>"
            # left + right folded tails (deeper gold, with a V-notch at the tip)
            "<path d='M4 14 L30 14 L30 42 L15 33 L2 40 Z' fill='%s'/>"
            "<path d='M296 14 L270 14 L270 42 L285 33 L298 40 Z' fill='%s'/>"
            # main band with gentle notched ends
            "<path d='M20 4 L280 4 L272 17 L280 30 L20 30 L28 17 Z' "
            "fill='url(#rg)' stroke='%s' stroke-width='1.5'/>"
            "</svg>" % (light, gold, gold, dark, dark, dark)
        )
        b64 = base64.b64encode(svg.encode('utf-8')).decode('ascii')
        return Markup('data:image/svg+xml;base64,' + b64)

    @api.model
    def report_cloud_title_svg(self, fill='#8B5A2B', edge='#FFF7E6'):
        """Cloudy blot behind the tournament name (PNG data URI).

        Drawn with overlapping circles (not a stretched SVG) so the silhouette
        stays soft and cloud-like at banner aspect ratios. Primary fill with a
        lighter rim; title text is overlaid in HTML (same pattern as the ribbon).
        """
        import base64
        import io
        from markupsafe import Markup
        from PIL import Image, ImageDraw

        def _hex_rgb(value, fallback=(139, 90, 43)):
            raw = (value or '').lstrip('#')
            if len(raw) == 3:
                raw = ''.join(c * 2 for c in raw)
            try:
                return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))
            except Exception:
                return fallback

        fill_rgb = _hex_rgb(fill)
        edge_rgb = _hex_rgb(edge, (255, 247, 230))
        # Wide canvas matching the masthead banner aspect (~7.5:1)
        W, H = 860, 116
        # (cx, cy, r) — classic cloud puffs along the top + body
        lobes = (
            (70, 72, 48),
            (150, 48, 54),
            (250, 36, 62),
            (360, 30, 68),
            (470, 34, 64),
            (580, 42, 58),
            (680, 52, 52),
            (780, 70, 46),
            (200, 78, 50),
            (320, 82, 56),
            (450, 84, 58),
            (590, 80, 52),
            (430, 70, 120),  # soft body fill under the puffs
        )

        def _paint(scale, color):
            layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            for cx, cy, r in lobes:
                rr = r * scale
                box = (cx - rr, cy - rr, cx + rr, cy + rr)
                draw.ellipse(box, fill=color + (255,))
            return layer

        canvas = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        canvas.alpha_composite(_paint(1.12, edge_rgb))
        canvas.alpha_composite(_paint(1.0, fill_rgb))
        buf = io.BytesIO()
        canvas.save(buf, format='PNG', optimize=True)
        return Markup(
            'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        )

    @api.model
    def report_sport_hero_icon(self, sport, color):
        """Faint masthead silhouette, adapted to the game (cricket bat, etc.)."""
        name = {
            'cricket': 'bat',
            'football': 'run',
            'kabaddi': 'run',
            'badminton': 'shuttle',
        }.get(sport or 'cricket', 'bat')
        return self.report_pdf_icon(name, color)

    @api.model
    def report_sport_silhouette(self, sport, bg_color=None, tint=None):
        """Action silhouette for the masthead, chosen by game/sport.

        Transparent PNG assets are composited onto ``bg_color``. When ``tint``
        is set (e.g. white/silver for dark headers), opaque pixels are recolored
        while alpha is preserved — matching the reference light-on-dark hero.
        """
        import base64
        import io
        import logging
        from PIL import Image
        _logger = logging.getLogger(__name__)
        name = {
            'cricket': 'cricket',
            'football': 'football',
            'kabaddi': 'kabaddi',
            'badminton': 'badminton',
        }.get(sport or 'cricket', 'cricket')
        try:
            from odoo.modules.module import get_resource_path
            path = get_resource_path(
                'auction_module', 'static', 'src', 'assets', 'images',
                'sport_silhouettes', name + '.png')
            if not path:
                return ''
            fg = Image.open(path).convert('RGBA')
            if tint:
                # Transparent canvas + solid white figure (no plate / left border).
                # Feather the left side so the hero soft-blends into the mast.
                tint_rgb = self._report_hex_rgb(tint, (255, 255, 255))
                r, g, b, a = fg.split()
                a_body = a.point(lambda p: 255 if p >= 32 else 0)
                body = Image.new('RGB', fg.size, tint_rgb)
                out = Image.merge('RGBA', (*body.split(), a_body))
                box = out.getbbox()
                if box:
                    pad = 4
                    l, t, rgt, btm = box
                    out = out.crop((
                        max(0, l - pad), max(0, t - pad),
                        min(out.size[0], rgt + pad), min(out.size[1], btm + pad),
                    ))
                # Soft left fade (~28% width) so the figure blends into the mast
                fade_w = max(16, int(out.size[0] * 0.28))
                pixels = out.load()
                for x in range(fade_w):
                    # ease-in so the hard vertical edge disappears
                    t = x / float(fade_w)
                    factor = t * t
                    for y in range(out.size[1]):
                        r0, g0, b0, a0 = pixels[x, y]
                        if a0:
                            pixels[x, y] = (r0, g0, b0, int(a0 * factor))
                buf = io.BytesIO()
                out.save(buf, format='PNG', optimize=True)
                return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
            # Legacy: bake onto solid wash
            hex_bg = (bg_color or '#EAF0F9').lstrip('#')
            if len(hex_bg) == 3:
                hex_bg = ''.join(c * 2 for c in hex_bg)
            try:
                rgb = tuple(int(hex_bg[i:i + 2], 16) for i in (0, 2, 4))
            except Exception:
                rgb = (234, 240, 249)
            canvas = Image.new('RGBA', fg.size, rgb + (255,))
            canvas.paste(fg, (0, 0), fg)
            buf = io.BytesIO()
            canvas.convert('RGB').save(buf, format='PNG', optimize=True)
            return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        except Exception:
            _logger.debug('sport silhouette missing for %s', name, exc_info=True)
            return ''

    @api.model
    def report_role_column_label(self, sport):
        """Heading for the role/position column, adapted to the game/sport."""
        return {
            'football': 'Position',
            'badminton': 'Category',
            'kabaddi': 'Role',
            'cricket': 'Role',
        }.get(sport or 'cricket', 'Role')

    @staticmethod
    def _report_cricket_key(label):
        s = (label or '').lower()
        if 'keeper' in s or 'wk' in s or 'wicket' in s:
            return 'keeper'
        if 'all' in s:
            return 'all'
        if 'bowl' in s:
            return 'bowl'
        if 'bat' in s:
            return 'bat'
        return 'default'

    @staticmethod
    def _report_football_key(label):
        s = (label or '').lower()
        if 'keeper' in s or 'goal' in s or s.strip() == 'gk':
            return 'gk'
        if any(w in s for w in ('back', 'defen', 'sweeper', ' cb', ' rb', ' lb')):
            return 'def'
        if any(w in s for w in ('mid', 'cm', 'cdm', 'cam', 'playmak', 'wing', 'wide')):
            return 'mid'
        if any(w in s for w in ('forward', 'strik', 'attack', 'cf', 'st', 'winger')):
            return 'fwd'
        return 'default'

    @staticmethod
    def _report_kabaddi_key(raw, label):
        s = (raw or label or '').lower()
        if 'rid' in s or 'raid' in s:
            return 'raider'
        if 'defend' in s:
            return 'defender'
        if 'all' in s:
            return 'kall'
        return 'default'

    @staticmethod
    def _report_badminton_key(raw):
        s = (raw or '').lower()
        if 'mixed' in s:
            return 'mixed'
        if 'doubles' in s:
            return 'doubles'
        if 'singles' in s:
            return 'singles'
        return 'default'

    @api.model
    def report_player_role_meta(self, line, sport):
        """Role/position badge metadata for one roster line.

        ``line`` may be ``auction.auction.player`` or ``auction.team.player``;
        ``sport`` is the tournament ``tournament_type``. The value shown adapts
        to the game: cricket -> role, football -> playing position,
        kabaddi -> role, badminton -> event category.
        """
        sport = sport or 'cricket'
        if line and getattr(line, '_name', None) == 'auction.team.player':
            player = line
            fallback_role = player.role or ''
        else:
            player = line.player_id if line else self.env['auction.team.player']
            fallback_role = (line.role if line else '') or ''
        label = ''
        key = 'default'
        if sport == 'football':
            label = (player.dominant_position_id.name
                     if player and player.dominant_position_id else '') or fallback_role
            key = self._report_football_key(label)
        elif sport == 'kabaddi':
            raw = player.kabaddi_role if player else ''
            if raw:
                label = dict(player._fields['kabaddi_role'].selection).get(raw, '')
            label = label or fallback_role
            key = self._report_kabaddi_key(raw, label)
        elif sport == 'badminton':
            raw = player.badminton_category if player else ''
            if raw:
                label = dict(player._fields['badminton_category'].selection).get(raw, '')
            label = label or fallback_role
            key = self._report_badminton_key(raw or label)
        else:  # cricket (default)
            label = fallback_role or (player.role if player else '')
            key = self._report_cricket_key(label)
        pal = self._ROLE_PALETTE.get(key) or self._ROLE_PALETTE['default']
        icon = self.report_pdf_icon(pal['icon'], pal['fg']) if pal.get('icon') else ''
        return {
            'label': (label or '').strip().upper(),
            'fg': pal['fg'],
            'bg': pal['bg'],
            'icon': icon,
        }

    @api.model
    def report_roster_squad_size(self, auction, blank=False):
        """Total squad size = auction sheet players + icon players not on sheet.

        For the blank template, use max auction slots + icon extras so the
        header shows full intended squad capacity.
        """
        if not auction:
            return 0
        auction.ensure_one()
        on_sheet = set(auction.player_ids.mapped('player_id').ids)
        icon_extra = len(
            (auction.team_id.key_player_ids or self.env['auction.team.player']).filtered(
                lambda p: p.id not in on_sheet
            )
        )
        if blank:
            return int(auction.max_players or 0) + icon_extra
        return len(auction.player_ids) + icon_extra

    @api.model
    def report_roster_squad_rows(self, auction):
        """Squad rows for Print Roster: icon/reserved players first, then auction.

        Icon players from the team's key-player list that are not already on
        the auction sheet appear first. Reserved/icon rows show the tier name
        in the points column instead of a sold-for amount.
        """
        if not auction:
            return []
        auction.ensure_one()
        sport = (auction.tournament_id.tournament_type or 'cricket')
        tournament = auction.tournament_id
        auction_lines = auction.player_ids
        on_sheet = set(auction_lines.mapped('player_id').ids)

        def _initials(name):
            parts = (name or '').split()[:2]
            return ''.join([(p[:1] if p else '') for p in parts]).upper() or '#'

        def _photo_uri(binary):
            if not binary:
                return ''
            try:
                from odoo.tools.image import image_data_uri
                return image_data_uri(binary)
            except Exception:
                import base64
                raw = binary if isinstance(binary, (bytes, bytearray)) else str(binary).encode('ascii')
                return 'data:image/png;base64,' + (
                    raw.decode('ascii') if isinstance(binary, str) else base64.b64encode(raw).decode('ascii')
                )

        def _is_reserved_or_icon(player):
            if not player:
                return False
            if player.icon_player:
                return True
            tier = player.tier_id
            return bool(tier and getattr(tier, 'is_an_icon_tier', False))

        rows = []
        icons = (auction.team_id.key_player_ids or self.env['auction.team.player']).filtered(
            lambda p: p.id not in on_sheet
        ).sorted(key=lambda p: ((p.name or '').lower(), p.id))
        def _tier_label(player):
            name = (player.tier_id.name if player and player.tier_id else '') or ''
            return name.strip().upper()

        for player in icons:
            tier_name = _tier_label(player)
            rows.append({
                'name': player.name or '',
                'photo_uri': _photo_uri(player.photo),
                'initials': _initials(player.name),
                'contact': player.contact or '',
                'points_is_tier': True,
                'tier_label': tier_name,
                'points_html': '',
                'is_icon': True,
                'rmeta': self.report_player_role_meta(player, sport),
            })

        for line in auction_lines:
            player = line.player_id
            reserved = _is_reserved_or_icon(player)
            tier_name = _tier_label(player) if reserved else ''
            points_html = ''
            if not reserved and tournament:
                points_html = tournament.format_points_pdf(line.points or 0)
            rows.append({
                'name': (player.name if player else '') or '',
                'photo_uri': _photo_uri(player.photo if player else False),
                'initials': _initials(player.name if player else ''),
                'contact': line.contact or (player.contact if player else '') or '',
                'points_is_tier': reserved,
                'tier_label': tier_name,
                'points_html': points_html,
                'is_icon': bool(player and player.icon_player),
                'rmeta': self.report_player_role_meta(line, sport),
            })
        return rows

    @api.model
    def report_pdf_icon(self, name, color='#C6A15B'):
        """Return a theme-coloured SVG icon as a base64 data URI.

        Builds the markup in memory only (no network, no ORM), so it is cheap
        enough to precompute once per report and reuse across rows.
        """
        import base64
        from markupsafe import Markup
        path = self._PDF_ICON_PATHS.get(name)
        if not path:
            return Markup('')
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'>"
            "<path fill='%s' d='%s'/></svg>" % (color, path)
        )
        b64 = base64.b64encode(svg.encode('utf-8')).decode('ascii')
        return Markup('data:image/svg+xml;base64,' + b64)

    @api.model
    def report_brand_logo_data_uri(self, dark=False):
        """AuctionChamp logo as PNG data URI for PDF (wkhtmltopdf-safe).

        Uses the same brand asset as projector / registration pages
        (``static/src/assets/images/logo.svg``), rasterized so PDF engines
        that do not render SVG still show the authentic mark.

        :param dark: when True, use navy logo (for light theme footers like Lemon).
        """
        import base64
        import logging

        _logger = logging.getLogger(__name__)
        try:
            from odoo.modules.module import get_resource_path
            if dark:
                path = get_resource_path(
                    'auction_module', 'static', 'img', 'logo_navy.svg')
            else:
                path = get_resource_path(
                    'auction_module', 'static', 'src', 'assets', 'images', 'logo.svg')
            if not path:
                return ''
            with open(path, 'rb') as svg_file:
                svg_bytes = svg_file.read()
            try:
                import cairosvg
                png_bytes = cairosvg.svg2png(bytestring=svg_bytes, output_width=482)
            except Exception:
                # Fallback: embed SVG directly if cairosvg is unavailable
                return 'data:image/svg+xml;base64,' + base64.b64encode(svg_bytes).decode('ascii')
            return 'data:image/png;base64,' + base64.b64encode(png_bytes).decode('ascii')
        except Exception:
            _logger.debug('Could not load AuctionChamp brand logo for PDF', exc_info=True)
            return ''

    @api.model
    def report_roster_theme_palette(self, theme=None):
        """PDF roster color palette keyed by tournament ``player_display_template``.

        Returns a flat dict of hex colors for QWeb headers / tables / footer.
        Unknown themes fall back to Vanilla.
        """
        theme = (theme or 'vanilla').strip().lower()
        palettes = {
            'vanilla': {
                'primary': '#5B7EB8',
                'primary_dark': '#3D5F94',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#E8EEFA',
                'ink': '#1A3560',
                'page_bg': '#C9D8F0',
                'card_bg': '#F0F4FC',
                'card_border': '#C5D4F0',
                'row_alt': '#F4F7FC',
                'subtle': '#7A8DA8',
                'body': '#3A4A5E',
                'remaining': '#B8F0C8',
                'brand_dark': False,
            },
            'butterscotch': {
                'primary': '#B3801F',
                'primary_dark': '#7C531A',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#FFF7E6',
                'ink': '#241809',
                'page_bg': '#E8D9A8',
                'card_bg': '#FFF8E8',
                'card_border': '#E8D4A0',
                'row_alt': '#FFFBF0',
                'subtle': '#9A7A40',
                'body': '#5A4020',
                'remaining': '#D4F0B8',
                'brand_dark': False,
            },
            'strawberry': {
                'primary': '#C2185B',
                'primary_dark': '#880E4F',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#FFD6E8',
                'ink': '#1A0A12',
                'page_bg': '#F0D4E0',
                'card_bg': '#FFF5F9',
                'card_border': '#F8BBD0',
                'row_alt': '#FFF0F5',
                'subtle': '#9D174D',
                'body': '#5A3048',
                'remaining': '#C8F0D0',
                'brand_dark': False,
            },
            'cherry': {
                'primary': '#DC143C',
                'primary_dark': '#9A0F22',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#FFECEC',
                'ink': '#180405',
                'page_bg': '#F2D4D2',
                'card_bg': '#FFF5F6',
                'card_border': '#E0A0A8',
                'row_alt': '#FFF0F2',
                'subtle': '#9A5060',
                'body': '#5A3038',
                'remaining': '#C8F0D0',
                'brand_dark': False,
            },
            'pistah': {
                'primary': '#2F7D32',
                'primary_dark': '#1C4D2A',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#ECFCE8',
                'ink': '#06140A',
                'page_bg': '#D4EAD0',
                'card_bg': '#F2FAF0',
                'card_border': '#A7D1A0',
                'row_alt': '#F6FCF4',
                'subtle': '#5A8A55',
                'body': '#3A5A40',
                'remaining': '#C8F0B8',
                'brand_dark': False,
            },
            'lemon': {
                'primary': '#C9A400',
                'primary_dark': '#8F7400',
                'on_primary': '#1F1A0A',
                'muted_on_primary': '#3D3210',
                'ink': '#1F1A0A',
                'page_bg': '#EBE3B8',
                'card_bg': '#FBF6E8',
                'card_border': '#E8DDB8',
                'row_alt': '#FFFDF5',
                'subtle': '#6E5A00',
                'body': '#5C4A14',
                'remaining': '#2F7D32',
                'brand_dark': True,
            },
            'standard': {
                'primary': '#1058B0',
                'primary_dark': '#0D47A1',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#E8F1FB',
                'ink': '#1A202C',
                'page_bg': '#C2D6EC',
                'card_bg': '#F4F8FC',
                'card_border': '#E2E8F0',
                'row_alt': '#F4F8FC',
                'subtle': '#4A5568',
                'body': '#1A202C',
                'remaining': '#B8F0C8',
                'brand_dark': False,
            },
            'blueberry': {
                'primary': '#2563EB',
                'primary_dark': '#1E3A8A',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#DBEAFE',
                'ink': '#050A14',
                'page_bg': '#C0D4F5',
                'card_bg': '#EFF6FF',
                'card_border': '#93C5FD',
                'row_alt': '#F5F9FF',
                'subtle': '#64748B',
                'body': '#334155',
                'remaining': '#B8F0C8',
                'brand_dark': False,
            },
            'blackberry': {
                'primary': '#7629D9',
                'primary_dark': '#4C1D95',
                'on_primary': '#FFFFFF',
                'muted_on_primary': '#EDE9FE',
                'ink': '#101113',
                'page_bg': '#DDD4EE',
                'card_bg': '#F5F3F7',
                'card_border': '#C4B5D6',
                'row_alt': '#FAFAFB',
                'subtle': '#6B7280',
                'body': '#374151',
                'remaining': '#B8F0C8',
                'brand_dark': False,
            },
        }
        base = dict(palettes.get(theme) or palettes['vanilla'])
        base.setdefault('page_bg', base.get('card_bg') or '#F0F4FC')
        return base

    @api.model
    def report_roster_row_metrics(self, row_count):
        """Dynamic row sizing so the player table fills one A4 page.

        Fewer players → taller rows / larger photos.
        More players (up to ~20) → tighter rows so content stays on one page.
        """
        n = max(int(row_count or 1), 1)
        # Keep headroom for the larger masthead + in-flow footer on one A4 page.
        budget_px = 600
        row_h = int(budget_px / n)
        # Clamp: stay readable at 20 players, expand for smaller squads
        row_h = max(22, min(64, row_h))

        photo = max(18, min(56, row_h - 10))
        pad_y = max(2, min(18, (row_h - photo) // 2))
        pad_x = 6 if row_h >= 36 else 4

        if row_h >= 52:
            font_name, font_cell, font_role, font_points = 14, 12, 11, 15
        elif row_h >= 40:
            font_name, font_cell, font_role, font_points = 12, 10, 9, 13
        else:
            font_name, font_cell, font_role, font_points = 10, 9, 8, 11

        return {
            'row_h': row_h,
            'photo': photo,
            'pad_y': pad_y,
            'pad_x': pad_x,
            'font_name': font_name,
            'font_cell': font_cell,
            'font_role': font_role,
            'font_points': font_points,
            'photo_cell_w': photo + 8,
        }

    @api.model
    def report_roster_page_spans(self, row_count, summary_lines=0):
        """Fixed-height page slices for the squad PDF.

        Rows stay a constant height. They are not scaled down to squeeze a
        squad onto one sheet. The opening page carries the full header. The
        closing page also carries the budget, tier limits, and bid slabs, so
        a tall configuration block leaves fewer player rows there.

        ``summary_lines`` is the longer of the tier-limit and bid-slab lists
        already loaded on the auction. It only changes the slice sizes.
        """
        n = max(int(row_count or 0), 0)
        if n == 0:
            return [(0, 0)]
        summary = max(int(summary_lines or 0), 0)
        # A long tier or slab table consumes the closing page, so fewer
        # player rows share that sheet. Four config rows fit the default budget.
        extra = max(0, summary - 4) // 2
        one_page = max(4, 10 - extra)
        close_cap = max(6, 13 - extra)
        if n <= one_page:
            return [(0, n)]

        open_cap, full_cap = 12, 15
        sizes = []
        left = n
        while left > 0:
            cap = open_cap if not sizes else full_cap
            take = min(cap, left)
            sizes.append(take)
            left -= take

        if sizes[-1] > close_cap:
            extra_rows = sizes[-1] - close_cap
            if len(sizes) == 1:
                if extra_rows >= 4:
                    sizes = [extra_rows, close_cap]
                elif n >= 8 and close_cap <= 8:
                    first = max(4, n // 2)
                    sizes = [first, n - first]
            else:
                prev_cap = open_cap if len(sizes) == 2 else full_cap
                space = max(0, prev_cap - sizes[-2])
                if extra_rows < 4 and space < extra_rows:
                    pass  # a slightly taller closing page beats a 1–3 row sheet
                else:
                    move = min(space, extra_rows)
                    sizes[-2] += move
                    extra_rows -= move
                    sizes[-1] = close_cap
                    if extra_rows >= 4:
                        sizes.insert(-1, extra_rows)
                    elif extra_rows:
                        sizes[-1] += extra_rows

        # Pull a short closing page up to six rows when the page before it
        # can spare them. A six-row close still leaves room for the summary.
        if len(sizes) >= 2 and sizes[-1] < 6:
            need = 6 - sizes[-1]
            floor = 8 if len(sizes) == 2 else 10
            if sizes[-2] - need >= floor:
                sizes[-2] -= need
                sizes[-1] += need

        spans = []
        cursor = 0
        for size in sizes:
            if size <= 0:
                continue
            spans.append((cursor, size))
            cursor += size
        return spans or [(0, n)]

    def to_js_dict(self):
        """Payload for frontend formatters."""
        self.ensure_one()
        return {
            'id': self.id,
            'name': self.name or 'Points',
            'symbol': self.symbol or 'PTS',
            'position': self.position or 'after',
            'with_space': bool(self.with_space),
        }

    @api.model
    def default_unit(self):
        """Return the master PTS unit (xmlid), creating a fallback if missing.

        Safe during registry init: if the table is not ready yet, return an
        empty recordset instead of querying/creating.
        """
        cr = self.env.cr
        # Table may not exist yet while models are being `_auto_init`'d.
        cr.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_name = 'auction_point_unit' LIMIT 1"
        )
        if not cr.fetchone():
            return self.browse()

        unit = self.env.ref('auction_module.point_unit_pts', raise_if_not_found=False)
        if unit:
            return unit.sudo()
        unit = self.sudo().with_context(active_test=False).search(
            [('symbol', '=', 'PTS')], limit=1
        )
        if unit:
            return unit
        # Fallback only when master data is not loaded yet.
        return self.sudo().create({
            'name': 'Points',
            'symbol': 'PTS',
            'position': 'after',
            'with_space': True,
            'sequence': 1,
        })
