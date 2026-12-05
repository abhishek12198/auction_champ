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
    def report_sport_silhouette(self, sport, bg_color=None):
        """Blue action-silhouette for the masthead, chosen by game/sport.

        Transparent PNG assets (black knocked out) are composited onto the
        theme page wash (``bg_color``) so wkhtmltopdf shows no alpha box and
        the figure blends with the tinted header.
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

        ``line`` is an ``auction.auction.player`` record; ``sport`` is the
        tournament ``tournament_type``. The value shown adapts to the game:
        cricket -> role, football -> playing position, kabaddi -> role,
        badminton -> event category. Returns label + badge colours + icon.
        """
        sport = sport or 'cricket'
        player = line.player_id if line else self.env['auction.team.player']
        label = ''
        key = 'default'
        if sport == 'football':
            label = (player.dominant_position_id.name
                     if player and player.dominant_position_id else '') or (line.role or '')
            key = self._report_football_key(label)
        elif sport == 'kabaddi':
            raw = player.kabaddi_role if player else ''
            if raw:
                label = dict(player._fields['kabaddi_role'].selection).get(raw, '')
            label = label or (line.role or '')
            key = self._report_kabaddi_key(raw, label)
        elif sport == 'badminton':
            raw = player.badminton_category if player else ''
            if raw:
                label = dict(player._fields['badminton_category'].selection).get(raw, '')
            label = label or (line.role or '')
            key = self._report_badminton_key(raw or label)
        else:  # cricket (default)
            label = (line.role or '') or (player.role if player else '')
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
