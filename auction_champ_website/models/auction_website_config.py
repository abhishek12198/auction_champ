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
import os
import re

from odoo import api, models, fields
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

TESTIMONIAL_MEDIA_DIR = '/var/www/auctionchamp/media/testimonials'
TESTIMONIAL_VIDEO_MAX = 12 * 1024 * 1024
TESTIMONIAL_POSTER_MAX = 1024 * 1024
_TESTIMONIAL_DEFAULTS = (
    {
        'text': (
            'Managing our auction became effortless with AuctionChamp. '
            'The live bidding dashboard is incredibly smooth.'
        ),
        'author': 'Rajesh Kumar',
        'role': 'Tournament Organizer',
    },
    {
        'text': (
            'Player registration and auction management saved us countless hours. '
            'Highly recommended for every league.'
        ),
        'author': 'Suresh Patel',
        'role': 'League Manager',
    },
    {
        'text': (
            'Professional auction experience for players and team owners. '
            'The live display screen is outstanding.'
        ),
        'author': 'Anil Sharma',
        'role': 'Team Owner',
    },
)

_YOUTUBE_ID_RE = re.compile(
    r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|live/|shorts/))'
    r'([A-Za-z0-9_-]{11})'
)


class AuctionWebsiteConfig(models.Model):
    _name = 'auction.website.config'
    _description = 'AuctionChamp Website Configuration'
    _rec_name = 'hero_headline'

    # ── Hero ──────────────────────────────────────────────────────────────
    hero_headline = fields.Char(
        string='Hero Headline',
        default="The Ultimate Global Platform for Sports Auctions & Tournament Management",
    )
    hero_subheading = fields.Text(
        string='Hero Sub-heading',
        default=(
            "Manage Player Registrations, Premier Sports Auctions, Teams, Fixtures, "
            "Points Tables, Live Updates and Tournament Operations from one "
            "powerful platform."
        ),
    )
    demo_url = fields.Char(
        string='Request Demo URL',
        default='#contact',
        help='URL for the "Request Demo" button in the hero section.',
    )
    how_to_start_url = fields.Char(
        string='How to Start video URL',
        help='YouTube link for the homepage “How to Start” button '
             '(watch, youtu.be, Shorts, or embed URL).',
    )
    watch_auction_url = fields.Char(
        string='Watch Live Auction URL',
        default='/auction/showcase',
        help='URL for the "Watch Live Auction" button.',
    )
    hero_video = fields.Binary(
        string='Hero background video',
        attachment=True,
        help='MP4 played behind the homepage headline. Leave empty to keep the default image.',
    )
    hero_video_filename = fields.Char(string='Hero video filename')

    # ── Statistics (labels only — values are computed live from the DB) ──
    stat_1_label = fields.Char(string='Stat 1 — Label', default='Tournaments Managed')
    stat_2_label = fields.Char(string='Stat 2 — Label', default='Players Registered')
    stat_3_label = fields.Char(string='Stat 3 — Label', default='Teams Managed')
    stat_4_label = fields.Char(string='Stat 4 — Label', default='Live Auctions')

    # ── Testimonials ──────────────────────────────────────────────────────
    testimonial_1_text = fields.Text(
        string='Testimonial 1 — Text',
        default='Managing our auction became effortless with AuctionChamp. The live bidding dashboard is incredibly smooth.',
    )
    testimonial_1_author = fields.Char(string='Testimonial 1 — Author', default='Rajesh Kumar')
    testimonial_1_role = fields.Char(string='Testimonial 1 — Role', default='Tournament Organizer')

    testimonial_2_text = fields.Text(
        string='Testimonial 2 — Text',
        default='Player registration and auction management saved us countless hours. Highly recommended for every league.',
    )
    testimonial_2_author = fields.Char(string='Testimonial 2 — Author', default='Suresh Patel')
    testimonial_2_role = fields.Char(string='Testimonial 2 — Role', default='League Manager')

    testimonial_3_text = fields.Text(
        string='Testimonial 3 — Text',
        default='Professional auction experience for players and team owners. The live display screen is outstanding.',
    )
    testimonial_3_author = fields.Char(string='Testimonial 3 — Author', default='Anil Sharma')
    testimonial_3_role = fields.Char(string='Testimonial 3 — Role', default='Team Owner')

    testimonial_1_video = fields.Binary(string='Testimonial 1 — Video', attachment=True)
    testimonial_1_video_filename = fields.Char(string='Testimonial 1 — Video filename')
    testimonial_1_poster = fields.Binary(string='Testimonial 1 — Photo', attachment=True)
    testimonial_1_poster_ext = fields.Char(string='Testimonial 1 — Photo type')

    testimonial_2_video = fields.Binary(string='Testimonial 2 — Video', attachment=True)
    testimonial_2_video_filename = fields.Char(string='Testimonial 2 — Video filename')
    testimonial_2_poster = fields.Binary(string='Testimonial 2 — Photo', attachment=True)
    testimonial_2_poster_ext = fields.Char(string='Testimonial 2 — Photo type')

    testimonial_3_video = fields.Binary(string='Testimonial 3 — Video', attachment=True)
    testimonial_3_video_filename = fields.Char(string='Testimonial 3 — Video filename')
    testimonial_3_poster = fields.Binary(string='Testimonial 3 — Photo', attachment=True)
    testimonial_3_poster_ext = fields.Char(string='Testimonial 3 — Photo type')

    # ── Final CTA ─────────────────────────────────────────────────────────
    book_demo_url = fields.Char(
        string='Book Free Demo URL',
        default='#contact',
    )
    contact_sales_url = fields.Char(
        string='Contact Sales URL',
        default='mailto:sales@auctionchamp.in',
    )

    # ── Contact ───────────────────────────────────────────────────────────
    contact_email = fields.Char(string='Contact Email', default='support@auctionchamp.in')
    contact_phone = fields.Char(string='Contact Phone', default='+91 XXXXX XXXXX')

    # ── Social Media ──────────────────────────────────────────────────────
    social_facebook = fields.Char(string='Facebook URL')
    social_twitter = fields.Char(string='Twitter / X URL')
    social_instagram = fields.Char(string='Instagram URL')
    social_youtube = fields.Char(string='YouTube URL')

    # ── Footer ────────────────────────────────────────────────────────────
    footer_tagline = fields.Char(
        string='Footer Tagline',
        default='Powering the Future of Premier Sports Auctions & Tournament Management',
    )
    about_us_text = fields.Text(
        string='About Us Text',
        default=(
            "AuctionChamp is India's leading premier sports auction and tournament "
            "management platform, trusted by hundreds of organizers across "
            "the country."
        ),
    )

    def _rebrand_cricket_auction_copy(self):
        """Replace stored website copy that still uses retired wording."""
        replacements = (
            (
                "India's Complete Premier Sports Auction & Tournament Management Platform",
                "The Ultimate Global Platform for Sports Auctions & Tournament Management",
            ),
            ('Cricket Auctions', 'Premier Sports Auctions'),
            ('cricket auctions', 'premier sports auctions'),
            ('Cricket Auction', 'Premier Sports Auction'),
            ('cricket auction', 'premier sports auction'),
            ('Auction Automation', 'Live Auctions'),
        )
        fields_list = (
            'hero_headline', 'hero_subheading', 'footer_tagline', 'about_us_text',
            'stat_4_label',
        )
        for rec in self:
            vals = {}
            for fname in fields_list:
                val = rec[fname] or ''
                new = val
                for old, repl in replacements:
                    new = new.replace(old, repl)
                if new != val:
                    vals[fname] = new
            if vals:
                rec.write(vals)

    @api.constrains('hero_video', 'hero_video_filename')
    def _check_hero_video_mp4(self):
        for rec in self:
            if not rec.with_context(bin_size=True).hero_video:
                continue
            name = (rec.hero_video_filename or '').strip().lower()
            if name and not name.endswith('.mp4'):
                raise ValidationError(
                    'The homepage background must be an MP4 file.'
                )

    def hero_video_url(self):
        """Public URL for the homepage background video."""
        self.ensure_one()
        return '/auction/website/hero-video?v=%s' % self._media_stamp()

    def _media_stamp(self):
        self.ensure_one()
        if not self.write_date:
            return str(self.id)
        stamp = fields.Datetime.to_string(self.write_date)
        return stamp.replace('-', '').replace(':', '').replace(' ', '')

    def _testimonial_media_dir(self):
        configured = self.env['ir.config_parameter'].sudo().get_param(
            'auction_champ_website.testimonial_media_dir'
        )
        return configured or TESTIMONIAL_MEDIA_DIR

    @staticmethod
    def _image_ext(data):
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            return 'png'
        if data.startswith(b'\xff\xd8\xff'):
            return 'jpg'
        if len(data) >= 12 and data.startswith(b'RIFF') and data[8:12] == b'WEBP':
            return 'webp'
        return ''

    def _prepare_testimonial_vals(self, vals):
        """Reject oversized or unexpected uploads before they are stored."""
        for slot in (1, 2, 3):
            video_key = 'testimonial_%s_video' % slot
            if vals.get(video_key):
                name = (vals.get('testimonial_%s_video_filename' % slot) or '').strip().lower()
                data = base64.b64decode(vals[video_key])
                if name and not name.endswith('.mp4'):
                    raise ValidationError('Testimonial videos must be MP4 files.')
                if not name and data[4:8] != b'ftyp':
                    raise ValidationError('Testimonial videos must be MP4 files.')
                if len(data) > TESTIMONIAL_VIDEO_MAX:
                    raise ValidationError(
                        'Keep each testimonial video under 12 MB. '
                        'A 20–40 second clip at 720p is enough.'
                    )
            poster_key = 'testimonial_%s_poster' % slot
            if poster_key not in vals:
                continue
            if not vals[poster_key]:
                vals['testimonial_%s_poster_ext' % slot] = False
                continue
            data = base64.b64decode(vals[poster_key])
            if len(data) > TESTIMONIAL_POSTER_MAX:
                raise ValidationError(
                    'The testimonial photo must be under 1 MB. A small JPG or WebP is enough.'
                )
            ext = self._image_ext(data)
            if not ext:
                raise ValidationError(
                    'The testimonial photo must be a JPG, PNG, or WebP image.'
                )
            vals['testimonial_%s_poster_ext' % slot] = ext

    def _publish_testimonial_media(self):
        """Copy clips and photos to disk so nginx can serve them without Odoo."""
        directory = self._testimonial_media_dir()
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            _logger.warning(
                'Testimonial media directory is not writable: %s', directory, exc_info=True,
            )
            return
        for rec in self:
            src = rec.with_context(bin_size=False)
            for slot in (1, 2, 3):
                video_path = os.path.join(directory, '%s.mp4' % slot)
                video = src['testimonial_%s_video' % slot]
                if video:
                    self._write_media_file(video_path, base64.b64decode(video))
                elif os.path.isfile(video_path):
                    os.remove(video_path)
                keep = src['testimonial_%s_poster_ext' % slot] or ''
                poster = src['testimonial_%s_poster' % slot]
                for ext in ('jpg', 'png', 'webp'):
                    path = os.path.join(directory, '%s.%s' % (slot, ext))
                    if ext == keep and poster:
                        self._write_media_file(path, base64.b64decode(poster))
                    elif os.path.isfile(path):
                        os.remove(path)

    @staticmethod
    def _write_media_file(path, data):
        temporary = path + '.tmp'
        with open(temporary, 'wb') as handle:
            handle.write(data)
        os.replace(temporary, path)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._prepare_testimonial_vals(vals)
        records = super().create(vals_list)
        records._publish_testimonial_media()
        return records

    def write(self, vals):
        self._prepare_testimonial_vals(vals)
        result = super().write(vals)
        if any(
            key.startswith('testimonial_') and (
                key.endswith('_video') or key.endswith('_poster')
            )
            for key in vals
        ):
            self._publish_testimonial_media()
        return result

    def testimonial_cards(self):
        """Homepage cards. Video URLs are empty until a clip is attached."""
        self.ensure_one()
        rec = self.with_context(bin_size=True)
        stamp = self._media_stamp()
        cards = []
        for slot, default in enumerate(_TESTIMONIAL_DEFAULTS, start=1):
            author = rec['testimonial_%s_author' % slot] or default['author']
            video_url = ''
            poster_url = ''
            if rec['testimonial_%s_video' % slot]:
                video_url = '/media/testimonials/%s.mp4?v=%s' % (slot, stamp)
            poster_ext = rec['testimonial_%s_poster_ext' % slot] or ''
            if rec['testimonial_%s_poster' % slot] and poster_ext:
                poster_url = '/media/testimonials/%s.%s?v=%s' % (slot, poster_ext, stamp)
            cards.append({
                'text': rec['testimonial_%s_text' % slot] or default['text'],
                'author': author,
                'role': rec['testimonial_%s_role' % slot] or default['role'],
                'initial': (author[:1] or 'A').upper(),
                'video_url': video_url,
                'poster_url': poster_url,
            })
        return cards

    def how_to_start_embed_id(self):
        """11-character YouTube id for the homepage How to Start modal."""
        self.ensure_one()
        raw = (self.how_to_start_url or '').strip()
        if not raw:
            return ''
        if re.fullmatch(r'[A-Za-z0-9_-]{11}', raw):
            return raw
        match = _YOUTUBE_ID_RE.search(raw)
        return match.group(1) if match else ''

    @api.model
    def get_singleton(self):
        """Return the single config record, creating it with defaults if absent."""
        record = self.search([], limit=1)
        if not record:
            record = self.create({})
        record._rebrand_cricket_auction_copy()
        return record

    @staticmethod
    def _format_stat_count(count):
        """Format a DB count for the hero strip (e.g. 1234 → '1,234+')."""
        count = int(count or 0)
        if count <= 0:
            return '0'
        return '{:,}+'.format(count)

    @api.model
    def get_hero_stats(self):
        """Build hero statistics from live database counts.

        Includes archived (inactive) tournaments/teams/players so the strip
        reflects everything managed on the platform, not only current season.
        """
        config = self.get_singleton()
        env = self.env

        tournaments = env['auction.tournament'].sudo().with_context(
            active_test=False
        ).search_count([])
        players = env['auction.team.player'].sudo().with_context(
            active_test=False
        ).search_count([])
        teams = env['auction.team'].sudo().with_context(
            active_test=False
        ).search_count([])
        live_auctions = env['auction.tournament'].sudo().search_count([
            ('live_board_active', '=', True),
            ('active', '=', True),
        ])

        return {
            'stat_1_value': self._format_stat_count(tournaments),
            'stat_1_label': config.stat_1_label or 'Tournaments Managed',
            'stat_2_value': self._format_stat_count(players),
            'stat_2_label': config.stat_2_label or 'Players Registered',
            'stat_3_value': self._format_stat_count(teams),
            'stat_3_label': config.stat_3_label or 'Teams Managed',
            # Live auction count when boards are active; "Live" when idle.
            'stat_4_value': str(live_auctions) if live_auctions else 'Live',
            'stat_4_label': config.stat_4_label or 'Live Auctions',
        }
