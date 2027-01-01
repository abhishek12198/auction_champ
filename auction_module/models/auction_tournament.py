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

import json
import os
import re
import random
import time
import logging
import unicodedata
import base64
import calendar
from datetime import timedelta

from psycopg2 import OperationalError

from odoo import api, models, fields, _
from odoo.exceptions import UserError
from odoo.tools.image import image_data_uri, image_process
from odoo.exceptions import AccessError, UserError, ValidationError

_YOUTUBE_ID_RE = re.compile(
    r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|live/|shorts/))'
    r'([A-Za-z0-9_-]{11})'
)

import werkzeug
import werkzeug.exceptions

_logger = logging.getLogger(__name__)


def _generate_tournament_code(env):
    """Generate a unique AC#XXXXXXXXXXXX code (12 random digits)."""
    while True:
        digits = ''.join([str(random.randint(0, 9)) for _ in range(12)])
        code = 'AC#' + digits
        if not env['auction.tournament'].sudo().search([('tournament_code', '=', code)], limit=1):
            return code


def _slugify(text):
    """Convert a tournament name to a URL-friendly slug.
    E.g. 'SAKTHI BROTHERS PREMIER LEAGUE' → 'sakthi-brothers-premier-league'
    """
    value = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode('ascii')
    value = value.lower()
    value = re.sub(r'[^\w\s-]', '', value)
    value = re.sub(r'[\s_]+', '-', value)
    return value.strip('-')


def _get_default_tournament_logo(self):
    """Badge used when a tournament is saved without an uploaded logo."""
    img_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        'static', 'img', 'default_tournament_logo.jpg',
    )
    with open(img_path, 'rb') as handle:
        return base64.b64encode(handle.read())


class AuctionTournament(models.Model):
    _name = 'auction.tournament'
    _description = 'Tournament'
    _order = 'name asc, id asc'
    _inherit = [
        'auction.image.compress.mixin',
        'auction.tournament.security.mixin',
        'auction.live.snapshot.mixin',
    ]

    # logo/poster: JPEG portrait; QR code: PNG (lossless) to keep it scannable;
    # template/footer: slightly larger for print quality.
    _compressible_image_fields = {
        'logo':              (400,  400,  82, 'JPEG'),
        'poster_image':      (900,  1200, 82, 'JPEG'),
        'social_share_image': (1200, 630,  85, 'JPEG'),
        'payment_qr_image':  (600,  600,  0,  'PNG'),
        'template_image':    (1200, 900,  85, 'JPEG'),
        'report_footer':     (1200, 300,  85, 'JPEG'),
    }

    name = fields.Char(string="Name", required=True)
    slug = fields.Char(
        string='URL Slug',
        compute='_compute_slug',
        store=True,
        index=True,
        help='Auto-generated from the tournament name and used in public URLs. '
             'If that slug is already used by another tournament, including '
             'archived ones, a number is appended (-1, -2, …).',
    )
    description = fields.Char(string="Short Description", required=True)
    venue = fields.Many2one(
        'auction.location',
        string='Venue',
        ondelete='restrict',
        index=True,
        help='City / location from the Location Master.',
    )

    @api.model
    def _auction_name_list_order(self, order):
        """True when the list is using the default name order (or none)."""
        if not order:
            return True
        norm = ' '.join(str(order).replace(',', ' ').split()).lower()
        return norm in ('name', 'name asc', 'name asc id', 'name asc id asc')

    @api.model
    def search_read(self, domain=None, fields=None, offset=0, limit=None, order=None):
        """Active tournament first, then the rest by name.

        Only the master list (search_read) is reordered. Record searches used
        by live pages keep their own order.
        """
        if (
            self.env.context.get('auction_skip_active_pin')
            or not self._auction_name_list_order(order)
        ):
            return super().search_read(
                domain=domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        rows = super().search_read(
            domain=domain, fields=fields, offset=0, limit=None, order='name asc, id asc',
        )
        working_id = self.env.user.tournament_id.id or 0

        def _key(row):
            return (
                0 if working_id and row.get('id') == working_id else 1,
                (row.get('name') or '').lower(),
                row.get('id') or 0,
            )

        rows.sort(key=_key)
        if offset:
            rows = rows[int(offset):]
        if limit:
            rows = rows[:int(limit)]
        return rows

    def get_venue_label(self):
        """Display name of the Venue location (empty if unset)."""
        self.ensure_one()
        if not self.venue:
            return ''
        return (self.venue.complete_name or self.venue.name or '').strip()
    auction_date = fields.Date(
        string="Auction Date",
        help="Date of the player auction. Shown on the projector screen.",
    )
    auction_venue = fields.Char(
        string="Auction Venue",
        help="Venue / arena name for the auction day. Shown on the projector screen.",
    )
    logo = fields.Binary(
        'Logo',
        default=_get_default_tournament_logo,
        prefetch=False,
        help='Tournament logo. A default badge is saved when this is left empty.',
    )
    logo_card = fields.Binary(
        string='Logo (Card Print)',
        compute='_compute_logo_card',
        store=True,
        prefetch=False,
        help='Small JPEG logo for player-card PDFs to keep bulk prints light.',
    )
    active = fields.Boolean(default=True)
    subscription_paid = fields.Boolean(
        string='Subscription Paid',
        default=False,
        copy=False,
        help='Admin flag: whether the organizer has paid the tournament subscription. '
             'Shown read-only in Tournament Settings for organizers.',
    )
    player_appearance_algorithm = fields.Selection(
        [
            ('random', 'Lucky Dip'),
            ('linear', 'Roll Call'),
        ],
        string='Player Call-Up Mode',
        default='random',
        help='How the next player is brought into the auction: '
             'Lucky Dip — draw the next player at random; '
             'Roll Call — pick from the set list or roll the dice for a squad number.',
    )
    player_drawer_mode = fields.Selection(
        [
            ('automatic', 'Automatic'),
            ('manual', 'Manual'),
        ],
        string='Player Drawer?',
        default='automatic',
        help='Lucky Dip only. Automatic: after Sold or Unsold the next player '
             'is drawn onto the console. Manual: stamp the result on the photo '
             'and wait for Next Player.',
    )

    @api.onchange('need_id_card')
    def _onchange_need_id_card(self):
        if self.need_id_card:
            self.id_card_front_required = True
            self.id_card_back_required = True

    @api.constrains('need_id_card', 'id_card_front_required', 'id_card_back_required')
    def _check_id_card_sides(self):
        for rec in self:
            if rec.need_id_card and not rec.id_card_front_required and not rec.id_card_back_required:
                raise ValidationError(_(
                    'Turn on Front or Back when ID card is required, '
                    'or turn off Need ID Card?'
                ))

    @api.onchange('player_appearance_algorithm')
    def _onchange_lucky_dip_drawer_default(self):
        if self.player_appearance_algorithm == 'random':
            self.player_drawer_mode = 'automatic'

    def uses_manual_player_drawer(self):
        """True when Lucky Dip is set to wait for Next Player after a result."""
        self.ensure_one()
        return (
            self.player_appearance_algorithm == 'random'
            and (self.player_drawer_mode or 'automatic') == 'manual'
        )

    def result_stamp_hold_seconds(self, is_mystery=False):
        """How long the live-board Sold/Unsold stamp should stay active."""
        self.ensure_one()
        display_secs = (self.sold_display_seconds or 5) + 3
        if is_mystery or self.uses_manual_player_drawer():
            return max(display_secs, 14400)
        return display_secs

    @api.depends('other_attribute_label_ids', 'other_attribute_label_ids.show_on_display')
    def _compute_extra_attr_display_count(self):
        for tournament in self:
            tournament.extra_attr_display_count = len(
                tournament.other_attribute_label_ids.filtered('show_on_display')
            )

    team_max_points = fields.Integer(string="Max points alloted for a team")
    point_unit_id = fields.Many2one(
        'auction.point.unit',
        string='Player Value Unit',
        ondelete='restrict',
        # No Python default here: during module upgrade `_init_column` would
        # query auction.point.unit before that table exists. Defaults are
        # applied in create() and `_ensure_default_point_units`.
        help='Unit / sign shown with player values on live boards, consoles, '
             'and reports (e.g. PTS, ₹, $). Defaults to PTS.',
    )
    organizer_uid = fields.Many2one('res.users', 'Organizer')
    points_split_ids = fields.One2many('auction.tournament.point.split', 'tournament_id', 'Points Split')

    organizer_uids = fields.Many2many('res.users', 'auction_tournament_user_rel', 'tournament_id', 'user_id',
                                      'Organizers')

    team_ids = fields.One2many('auction.team', 'tournament_id', 'Teams')
    tier_ids = fields.One2many(
        'auction.player.tier', 'tournament_id',
        string='Player Tiers',
        help='Player tiers for this tournament (e.g. DEFAULT, A, B). '
             'A DEFAULT tier is created automatically when the tournament is created.',
    )
    other_attribute_label_ids = fields.One2many(
        'auction.tournament.attribute.label', 'tournament_id',
        string='Additional Attributes',
        help='Questionnaire collected on player registration for every sport. '
             'Up to 3 answers can be shown on the player card, projector and live URL.',
    )
    extra_attr_display_count = fields.Integer(
        string='Shown Additional Attributes',
        compute='_compute_extra_attr_display_count',
    )
    show_football_age = fields.Boolean(
        string='Show Age',
        default=False,
        help='Show Age on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    show_football_work_rate = fields.Boolean(
        string='Show Work Rate',
        default=False,
        help='Show Work Rate on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    show_football_height = fields.Boolean(
        string='Show Height',
        default=False,
        help='Show Height on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    show_football_weight = fields.Boolean(
        string='Show Weight',
        default=False,
        help='Show Weight on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    show_football_playing_style = fields.Boolean(
        string='Show Playing Style',
        default=False,
        help='Show Playing Style on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    show_football_strength = fields.Boolean(
        string='Show Strength',
        default=False,
        help='Show Strength on the football registration form, projector, live board, '
             'and player showcase. Hidden by default.',
    )
    template_image = fields.Binary('Template Image')
    report_footer = fields.Binary('Footer')
    rules_regulations = fields.Html("Rules and Regulations")
    tournament_type = fields.Selection(
        [
            ('cricket', 'Cricket'),
            ('football', 'Football'),
            ('badminton', 'Badminton'),
            ('kabaddi', 'Kabaddi'),
        ],
        default='cricket',
        string='Game / Sport',
    )
    kanban_color = fields.Char(
        string='Kanban Color',
        default='#4f46e5',
        help='Hex color used to visually identify this tournament in kanban/list views.'
    )
    player_display_template = fields.Selection([
        ('standard', 'Standard'),
        ('lemon', 'Lemon'),
        ('vanilla', 'Vanilla'),
        ('butterscotch', 'Butterscotch'),
        ('strawberry', 'Strawberry'),
        ('cherry', 'Cherry'),
        ('pistah', 'Pistah'),
        ('blueberry', 'Blueberry'),
        ('blackberry', 'Blackberry'),
    ], string='Theme'
              '', default='standard', required=True)
    sold_display_seconds = fields.Integer(
        string='Sold Screen Duration (seconds)',
        default=5,
        help='How many seconds to show the SOLD celebration screen before advancing to the next player.'
    )
    automatic_sold_unsold = fields.Boolean(
        string='Fully Automated Auction',
        default=False,
        help='When enabled, after the owner bid window expires the player is marked Sold '
             'if any team bid, or Unsold if nobody bid, and display_auction loads the next player. '
             'When disabled, Sold / Unsold stay manual (current behaviour). '
             'Requires Owner Bid Window (seconds) greater than 0.',
    )
    # ── Live-board stamp tracking (set on sell/unsold, read by live-board endpoint) ──
    stamp_player_id   = fields.Many2one('auction.team.player', string='Stamp Player', copy=False)
    stamp_state       = fields.Char(string='Stamp State', copy=False)   # 'sold' | 'unsold'
    stamp_expires_at  = fields.Datetime(string='Stamp Expires At', copy=False)
    celebration_until = fields.Datetime(
        string='Celebration Until',
        copy=False,
        help='When the overlay should leave the sold card and show that the next player is coming. '
             'Published on the projector snapshot for the Redis live socket.',
    )
    reserved_next_player_id = fields.Many2one(
        'auction.team.player',
        string='Reserved Next Player',
        copy=False,
        help='Single source of truth for the next on-stage player while Sold/Unsold '
             'celebration runs. Stops two display_auction consoles from independently '
             'picking different next players during preview=1 prefetch.',
    )
    next_player_countdown = fields.Integer(
        string='Next Player Countdown (seconds)',
        default=5,
        help='How many seconds to count down on the "Next player out of the deck" overlay before revealing the new player.'
    )
    preset_points = fields.Char(
        string='Quick-Select Points',
        help='Comma-separated point values shown as quick-select buttons in the Sell Player modal. '
             'Example: 100,200,500,1000,1500'
    )
    tournament_date_ids = fields.One2many(
        'auction.tournament.date',
        'tournament_id',
        string='Tournament Dates (Lines)',
        help='Internal date lines. Prefer editing Tournament Dates.',
    )
    tournament_dates = fields.Char(
        string='Tournament Dates',
        help='One or more tournament days. Pick dates from the calendar; each appears as a tag.',
    )
    tournament_date = fields.Date(
        string='Tournament Date',
        help='Earliest tournament date (kept for sorting / compatibility). '
             'Add all days under Tournament Dates.',
    )
    tournament_date_display = fields.Char(
        string='Tournament Dates (Display)',
        compute='_compute_tournament_date_display',
        help='Formatted multi-day label used on registration forms, cards, and shares.',
    )
    tournament_date_kanban = fields.Char(
        string='Tournament Dates (Kanban)',
        compute='_compute_tournament_date_kanban',
        help='Kanban date label: one day, or earliest date - latest date.',
    )
    expose_player_contact = fields.Boolean(
        string="Unmask Player Contact?",
        default=False,
        help="When enabled, players' full mobile numbers are shown on player cards and the "
             "auction display. When disabled (default), the numbers are masked (e.g. 9XXXXXXXX8). "
             "Enabling requires accepting the privacy policy; the agreement is stored with "
             "user and timestamp.",
    )
    expose_player_contact_privacy_agreed = fields.Boolean(
        string="Contact Unmask Privacy Agreed",
        default=False,
        copy=False,
        readonly=True,
        help="True after the organizer accepted the privacy policy to unmask player contacts.",
    )
    expose_player_contact_agreed_user_id = fields.Many2one(
        'res.users',
        string="Agreed By",
        copy=False,
        readonly=True,
        help="User who accepted the privacy policy to unmask player contacts.",
    )
    expose_player_contact_agreed_date = fields.Datetime(
        string="Agreed On",
        copy=False,
        readonly=True,
        help="When the privacy policy was accepted for unmasking player contacts.",
    )
    expose_player_contact_policy_version = fields.Char(
        string="Privacy Policy Version",
        copy=False,
        readonly=True,
        help="Policy version / effective date acknowledged when unmasking was enabled.",
    )
    enable_jersey_section = fields.Boolean(
        "Jersy Included?",
        default=False,
        help="Show jersey customization fields (jersey name, number, size) in the public player registration form."
    )
    enable_track_section = fields.Boolean(
        "Track Included",
        default=False,
        help="Show Track Size as a required field on the public player registration form."
    )
    enable_org_id_registration = fields.Boolean(
        string="Show Org ID# in Registration",
        default=False,
        help="Show the optional organisation unique ID field on the public player registration form.",
    )
    expose_registered_org_id = fields.Boolean(
        string="Show Org ID# on Registered List",
        default=False,
        help="When enabled, Org ID# is visible on the public “players registered so far” "
             "popup. Only applies when Org ID# is collected on the registration form.",
    )
    expose_registered_address = fields.Boolean(
        string="Show Address on Registered List",
        default=False,
        help="When enabled, player address is visible on the public “players registered so far” "
             "popup so friends can recognise each other. Off by default.",
    )
    player_address_required = fields.Boolean(
        string="Address Required on Registration",
        default=False,
        help="When enabled, Location / Address is mandatory on /player/register. "
             "When disabled, the field stays optional.",
    )
    player_contact_unique = fields.Boolean(
        string="Unique Mobile on Registration",
        default=False,
        help="When enabled, each mobile number may register only once on "
             "/player/register. A second attempt is blocked and names the "
             "player already registered with that number.",
    )
    payment_instruction = fields.Text(
        string='Payment Instructions',
        help='Instructions shown in the Payment section of the player registration form. '
             'E.g. "Pay ₹500 via UPI to 9876543210@paytm and attach the screenshot below."',
    )
    payment_proof_required = fields.Boolean(
        string='Payment Attachment Required',
        default=False,
        help='When enabled, players must upload a payment proof attachment on the '
             'public registration form. When disabled, the upload is optional.',
    )
    need_id_card = fields.Boolean(
        string='Need ID Card?',
        default=False,
        help='When enabled, the Game step of player registration asks for an ID card. '
             'Applies to every sport.',
    )
    id_card_front_required = fields.Boolean(
        string='Front?',
        default=True,
        help='Require the front of the ID card on the registration form.',
    )
    id_card_back_required = fields.Boolean(
        string='Back?',
        default=True,
        help='Require the back of the ID card on the registration form.',
    )
    payment_qr_image = fields.Binary(
        string='Payment QR / Scanner',
        help='Upload a UPI QR code or payment scanner image (PNG recommended). '
             'Players can scan it directly from the registration page to complete payment.',
    )
    poster_image = fields.Binary(
        string='Tournament Poster',
        help='Upload a tournament poster image. It will be displayed on the player registration page '
             'in the sidebar, above the "Why Register?" section.',
    )
    social_share_image = fields.Binary(
        string='Social Share Image',
        help='Optional 1200×630 image used when this tournament URL is shared on '
             'WhatsApp, Telegram, Facebook, LinkedIn or X. If empty, the poster '
             'is used, then the logo, then the Auction Champ default.',
    )
    organizer_name = fields.Char(
        string='Organizer Name',
        help='Name of the person or organization running this tournament.',
    )
    organizer_contact = fields.Char(
        string='Organizer Contact',
        help='Mobile number or contact info for the tournament organizer.',
    )
    tournament_code = fields.Char(
        string='Tournament Code',
        readonly=True,
        copy=False,
        index=True,
        help='Unique identifier for this tournament, auto-generated on creation. '
             'Format: AC# followed by 12 digits.',
    )
    registration_open = fields.Boolean(
        "Registration Open",
        default=False,
        help="When enabled, the public player self-registration form is accessible. "
             "Disable this to close registrations at any point.",
    )
    whatsapp_group_link = fields.Char(
        string="WhatsApp Group Link",
        help="Paste the WhatsApp group invite link here. "
             "Players will see a 'Join WhatsApp Group' button on the registration success screen.",
    )
    live_board_active = fields.Boolean(
        string='Live Board Active',
        default=False,
        help='When enabled, the public /auction/live-board page streams live auction data. '
             'When disabled, visitors see an offline holding page instead.',
    )
    live_board_code_protected = fields.Boolean(
        string='Lock by Tournament Code',
        default=True,
        help='When enabled, public viewers must enter the Tournament Code once before '
             'they can open the live board. After a successful unlock, that browser is '
             'remembered (session + cookie) so they do not need to re-enter the code. '
             'When disabled, anyone with the live board URL can view it without a code.',
    )
    live_bid_sound = fields.Boolean(
        string='Live Bid Sound',
        default=True,
        help='When enabled, the public Live Board and Projector play a bell '
             'each time a team updates the live bid on the player on stage.',
    )
    sold_coin_sound = fields.Boolean(
        string='Sold Sound',
        default=True,
        help='When enabled, the Projector and Live Board play a cash-register '
             'sound once when a player is confirmed sold and the winning bid is saved.',
    )
    pool_draw_json = fields.Text(
        string='Saved Pool Draw',
        copy=False,
        help='JSON of the last saved pool draw from the Pool Generator.',
    )
    fixture_schedule_json = fields.Text(
        string='Saved Fixture Schedule',
        copy=False,
        help='JSON of the last saved fixture schedule from the Pool Generator.',
    )
    pool_draw_snapshot = fields.Binary(
        string='Pool Draw Snapshot',
        copy=False,
        attachment=True,
        help='PNG snapshot of the saved pool draw board.',
    )
    fixture_schedule_snapshot = fields.Binary(
        string='Fixture Snapshot',
        copy=False,
        attachment=True,
        help='PNG snapshot of the saved fixture schedule board.',
    )
    pool_draw_user_id = fields.Many2one(
        'res.users',
        string='Pool Generated By',
        copy=False,
        readonly=True,
        help='User who last generated or saved the pool draw.',
    )
    pool_draw_datetime = fields.Datetime(
        string='Pool Generated On',
        copy=False,
        readonly=True,
        help='When the pool draw was last generated or saved.',
    )
    fixture_schedule_user_id = fields.Many2one(
        'res.users',
        string='Fixture Generated By',
        copy=False,
        readonly=True,
        help='User who last generated or saved the fixture schedule.',
    )
    fixture_schedule_datetime = fields.Datetime(
        string='Fixture Generated On',
        copy=False,
        readonly=True,
        help='When the fixture schedule was last generated or saved.',
    )
    projector_board_mode = fields.Selection(
        [
            ('idle', 'Hidden'),
            ('pools', 'Pool Draw'),
            ('fixtures', 'Fixtures'),
        ],
        string='Projector Board',
        default='idle',
        copy=False,
        help='When set to pools/fixtures, the projector shows that board live '
             '(updated when pools or fixtures are generated).',
    )
    projector_board_reveal_until = fields.Datetime(
        string='Projector Reveal Until',
        copy=False,
        help='While in the future, projector shows a loading/reveal animation '
             'before displaying the pool or fixture board.',
    )

    def _snapshot_download_filename(self, kind):
        """Safe PNG filename for pool/fixture snapshot downloads."""
        self.ensure_one()
        base = (self.slug or self.name or 'tournament').strip()
        base = re.sub(r'[^\w\-]+', '_', base).strip('_') or 'tournament'
        return '%s_%s.png' % (base, kind)

    def action_download_pool_draw_snapshot(self):
        """Download the saved pool draw PNG from Pools & Fixtures."""
        self.ensure_one()
        if not self.pool_draw_snapshot:
            raise UserError(_('No pool draw snapshot is saved yet. '
                              'Save from the Pool Generator first.'))
        filename = self._snapshot_download_filename('pool_draw')
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/auction.tournament/%d/pool_draw_snapshot/%s?download=true' % (
                self.id, filename,
            ),
            'target': 'self',
        }

    def action_download_fixture_schedule_snapshot(self):
        """Download the saved fixture schedule PNG from Pools & Fixtures."""
        self.ensure_one()
        if not self.fixture_schedule_snapshot:
            raise UserError(_('No fixture snapshot is saved yet. '
                              'Save from the Pool Generator first.'))
        filename = self._snapshot_download_filename('fixture_schedule')
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/auction.tournament/%d/fixture_schedule_snapshot/%s?download=true' % (
                self.id, filename,
            ),
            'target': 'self',
        }

    def action_dismiss_projector_board(self):
        """Hide live pool/fixture overlay so the projector returns to auction view.

        Generating pools/fixtures sets ``projector_board_mode`` to pools/fixtures.
        Opening Player Showcase / putting a player on stage must clear that mode,
        otherwise the projector keeps showing the old board instead of the player.
        """
        to_clear = self.filtered(
            lambda t: (t.projector_board_mode and t.projector_board_mode != 'idle')
            or bool(t.projector_board_reveal_until)
        )
        if to_clear:
            to_clear.sudo().write({
                'projector_board_mode': 'idle',
                'projector_board_reveal_until': False,
            })
        return True

    def action_clear_pool_fixture_boards(self):
        """Wipe saved pools/fixtures and hide them on the projector."""
        for tournament in self:
            tournament.sudo().write({
                'pool_draw_json': False,
                'pool_draw_snapshot': False,
                'pool_draw_user_id': False,
                'pool_draw_datetime': False,
                'fixture_schedule_json': False,
                'fixture_schedule_snapshot': False,
                'fixture_schedule_user_id': False,
                'fixture_schedule_datetime': False,
                'projector_board_mode': 'idle',
                'projector_board_reveal_until': False,
            })
        return True

    break_time_active = fields.Boolean(
        string='Break Time',
        default=False,
        help='When enabled, the live board shows a "Break Time" screen to viewers. '
             'The auction can continue in the background. Disable to resume the live display.',
    )
    break_duration_minutes = fields.Integer(
        string='Break Duration (minutes)',
        default=2,
        help='Length of the countdown shown on the live board Break Time screen. '
             'The Pause button on the auction console asks for this each time, '
             'starting at 2 minutes. Set to 0 to show the screen without a countdown.',
    )
    break_started_at = fields.Datetime(
        string='Break Started At', copy=False, readonly=True,
    )
    auction_declared_complete = fields.Boolean(
        string='Auction Declared Complete',
        default=False,
        copy=False,
        help='When set, the display auction page shows the Thank You screen even if '
             'Draft or Unsold players remain, and the public Live Board is stopped. '
             'Opening remaining players from the resume screen clears this and '
             'starts the Live Board again.',
    )
    advertiser_ids = fields.One2many(
        'auction.advertiser', 'tournament_id', string='Advertisers / Sponsors',
        help='Upload sponsor or advertiser images. They rotate on the live board '
             'and are displayed prominently during break time.',
    )
    max_registrations = fields.Integer(
        string='Max Registrations',
        default=0,
        help='Maximum number of live players (draft, auction, sold, unsold). '
             'Deleted recycle-bin players do not count. '
             'Set to 0 for unlimited. Registration closes automatically when this limit is reached. '
             'When any regular (non-icon, non-mystery) tier has its own Max Registrations set, '
             'those tier limits must sum exactly to this tournament maximum.',
    )
    show_registration_capacity = fields.Boolean(
        string='Show Registration Capacity',
        default=True,
        help='When enabled, the public player registration form shows the '
             'Registration Capacity slab (slots left / progress). '
             'Turn off to hide that slab from players while still enforcing Max Registrations.',
    )
    show_registered_players = fields.Boolean(
        string='Show Players Registered So Far',
        default=True,
        help='When enabled, the public registration page shows the '
             '“Players registered so far” button and popup. On by default.',
    )
    show_registration_icon_players = fields.Boolean(
        string='Show Icon Players',
        default=False,
        help='When enabled, the public registration page shows the Icon Players '
             'button and popup. Off by default — icon assignments are usually '
             'not relevant during open registration.',
    )
    registered_player_count = fields.Integer(
        string='Registered Players',
        compute='_compute_player_state_counts',
        store=False,
        help='Current number of players in Draft state for this tournament.',
    )
    auction_player_count = fields.Integer(
        string='In Auction',
        compute='_compute_player_state_counts',
        store=False,
    )
    sold_player_count = fields.Integer(
        string='Sold',
        compute='_compute_player_state_counts',
        store=False,
    )
    icon_player_count = fields.Integer(
        string='Icons',
        compute='_compute_player_state_counts',
        store=False,
    )
    unsold_player_count = fields.Integer(
        string='Unsold',
        compute='_compute_player_state_counts',
        store=False,
    )
    auction_history_count = fields.Integer(
        string='Auction History',
        compute='_compute_auction_history_count',
        store=False,
        help='Number of auction history events for this tournament.',
    )
    deleted_player_ids = fields.One2many(
        'auction.team.player.deleted', 'tournament_id',
        string='Deleted Players',
    )
    deleted_player_count = fields.Integer(
        string='Deleted Player Count',
        compute='_compute_deleted_player_count',
        help='Players deleted from this tournament that have not been restored yet.',
    )
    registration_url = fields.Char(
        string='Player Registration URL',
        compute='_compute_urls',
        store=False,
        help='Share this public link with players so they can self-register for the tournament.',
    )
    publish_registration_on_website = fields.Boolean(
        string='Publish Registration on Website',
        default=False,
        help='When enabled, the website calendar tournament profile shows a '
             'Registration Form button in Overview. The live-board profile link '
             'never shows this button.',
    )
    admin_registration_url = fields.Char(
        string='Admin Registration URL',
        compute='_compute_urls',
        store=False,
        help='Organiser-only registration link. Unlock once with the tournament code; '
             'stays available until Max Registrations is reached even if public registration is closed.',
    )
    projector_url = fields.Char(
        string='Projector View URL',
        compute='_compute_urls',
        store=False,
        help='Open on the audience screen. Updates live while operators run '
             'display_auction (Random) or player_selector (Manual). '
             'Available only after auction rules are set for this tournament.',
    )
    youtube_url = fields.Char(
        string='YouTube Stream URL',
        help='Watch, Live, or youtu.be link used on the public Watch page. '
             'OBS overlay does not need this — it sits on the camera in OBS.',
    )
    youtube_overlay_url = fields.Char(
        string='YouTube Overlay URL',
        compute='_compute_urls',
        store=False,
        help='Transparent 1920×1080 page for OBS Browser Source. Updates from '
             'the same live projector snapshot (Redis/SSE). Available after '
             'auction rules are set.',
    )
    youtube_watch_url = fields.Char(
        string='YouTube Watch URL',
        compute='_compute_urls',
        store=False,
        help='Public page: YouTube stream plus player overlay. Available after '
             'auction rules are set. Paste a YouTube URL above for the embed.',
    )
    live_board_url = fields.Char(
        string='Live Board URL',
        compute='_compute_urls',
        store=False,
        help='Public share link for outsiders to watch the auction live '
             '(/…/auction/live-board). Board must be Live; optional Tournament Code gate applies.',
    )
    publish_live_board_on_website = fields.Boolean(
        string='Publish Live Board on Website',
        default=False,
        help='When enabled, the website calendar tournament profile shows a '
             'Live Board button in Overview. The live-board profile link never '
             'shows this button.',
    )
    has_teams = fields.Boolean(
        string='Has Teams',
        compute='_compute_has_teams',
        help='True when this tournament has at least one team.',
    )
    has_auction_rules = fields.Boolean(
        string='Auction Rules Set',
        compute='_compute_has_auction_rules',
        help='True when at least one auction rule (team purse / limits) exists '
             'for this tournament. Required before Player Console and Projector.',
    )
    auction_rule_ids = fields.One2many(
        'auction.auction', 'tournament_id', string='Auction Rules',
    )
    payment_tracker_url = fields.Char(
        string='Payment Tracker URL',
        compute='_compute_urls',
        store=False,
        help='Direct link to the Payment Tracker page for this tournament.',
    )
    bid_summary_url = fields.Char(
        string='Bid Summary URL',
        compute='_compute_urls',
        store=False,
        help='Public live bid summary / team balance dashboard '
             '(/…/auction/show/team/balance).',
    )
    squad_view_url = fields.Char(
        string='Squad View URL',
        compute='_compute_urls',
        store=False,
        help='Full-screen squad board for a TV or projector. Updates from the '
             'same live socket as Bid Summary when a player is sold.',
    )
    projector_screen_idle_min = fields.Integer(
        string='Projector screen idle (minutes)',
        default=0,
        help='Minutes with no touch, click, or key before the projector screen '
             'goes dark. 0 keeps the screen awake.',
    )
    live_board_screen_idle_min = fields.Integer(
        string='Live board screen idle (minutes)',
        default=0,
        help='Minutes with no touch, click, or key before the live board screen '
             'goes dark. 0 keeps the screen awake while the page stays open.',
    )
    bid_summary_screen_idle_min = fields.Integer(
        string='Bid summary screen idle (minutes)',
        default=1,
        help='Minutes with no touch, click, or key before the bid summary screen '
             'goes dark. 0 keeps the screen awake.',
    )
    dice_state = fields.Selection(
        [('idle', 'Idle'), ('rolling', 'Rolling'), ('result', 'Result')],
        string='Dice State', default='idle',
        help='Live state of the dice roll broadcast to the projector.',
    )
    dice_result = fields.Integer(string='Dice Result', default=0)
    live_snapshot_seq = fields.Integer(
        string='Live Snapshot Sequence',
        default=0,
        copy=False,
        help='PostgreSQL-authoritative version for shared live snapshots. '
             'Incremented in the same transaction as watched auction mutations. '
             'Redis stores a replica of this value and must never INCR it.',
    )

    def _compute_player_state_counts(self):
        """Compute all four player-state counts in a single read_group call.

        Uses active_test=False so that players belonging to a deactivated
        (archived) tournament — which are themselves archived — are still
        counted. This keeps the stat buttons accurate for inactive tournaments.
        """
        groups = self.env['auction.team.player'].sudo().with_context(active_test=False).read_group(
            [('tournament_id', 'in', self.ids)],
            ['tournament_id', 'state', 'icon_player'],
            ['tournament_id', 'state', 'icon_player'],
            lazy=False,
        )
        # Build per-tournament counters in one pass.
        counts = {tid: {'draft': 0, 'auction': 0, 'sold_non_icon': 0, 'unsold': 0, 'icon': 0} for tid in self.ids}
        for g in groups:
            tid = g['tournament_id'][0]
            state = g['state']
            is_icon = bool(g.get('icon_player'))
            c = counts.setdefault(tid, {'draft': 0, 'auction': 0, 'sold_non_icon': 0, 'unsold': 0, 'icon': 0})
            if state == 'draft':
                c['draft'] += g['__count']
            elif state == 'auction':
                c['auction'] += g['__count']
            elif state == 'unsold':
                c['unsold'] += g['__count']
            elif state == 'sold' and not is_icon:
                c['sold_non_icon'] += g['__count']
            if is_icon:
                c['icon'] += g['__count']
        # A reserved-tier player who was never flagged as an icon is still
        # kept out of the auction, the same as an icon player.
        held = self.env['auction.team.player'].sudo().with_context(active_test=False).read_group(
            [
                ('tournament_id', 'in', self.ids),
                ('icon_player', '=', False),
                ('tier_id.is_an_icon_tier', '=', True),
                ('state', 'in', ('auction', 'sold', 'unsold')),
            ],
            ['tournament_id', 'state'],
            ['tournament_id', 'state'],
            lazy=False,
        )
        for g in held:
            tid = g['tournament_id'][0] if g.get('tournament_id') else False
            c = counts.get(tid)
            if not c:
                continue
            n = g.get('__count') or 0
            state = g.get('state')
            if state == 'auction':
                c['auction'] = max(0, c['auction'] - n)
            elif state == 'unsold':
                c['unsold'] = max(0, c['unsold'] - n)
            elif state == 'sold':
                c['sold_non_icon'] = max(0, c['sold_non_icon'] - n)
        for rec in self:
            c = counts.get(rec.id, {})
            rec.registered_player_count = c.get('draft', 0)
            rec.auction_player_count    = c.get('auction', 0)
            rec.sold_player_count       = c.get('sold_non_icon', 0)
            rec.unsold_player_count     = c.get('unsold', 0)
            rec.icon_player_count       = c.get('icon', 0)

    def _compute_auction_history_count(self):
        groups = self.env['auction.history'].sudo().with_context(active_test=False).read_group(
            [('tournament_id', 'in', self.ids)],
            ['tournament_id'],
            ['tournament_id'],
        )
        counts = {
            g['tournament_id'][0]: g['tournament_id_count']
            for g in groups if g.get('tournament_id')
        }
        for rec in self:
            rec.auction_history_count = counts.get(rec.id, 0)

    def _compute_deleted_player_count(self):
        groups = self.env['auction.team.player.deleted'].sudo().read_group(
            [('tournament_id', 'in', self.ids), ('is_restored', '=', False)],
            ['tournament_id'],
            ['tournament_id'],
        )
        counts = {
            g['tournament_id'][0]: g['tournament_id_count']
            for g in groups if g.get('tournament_id')
        }
        for rec in self:
            rec.deleted_player_count = counts.get(rec.id, 0)

    @api.depends('name')
    @api.depends('logo')
    def _compute_logo_card(self):
        for tournament in self:
            if tournament.logo:
                try:
                    tournament.logo_card = image_process(
                        tournament.logo,
                        size=(96, 96),
                        quality=60,
                        output_format='JPEG',
                    )
                except Exception:
                    tournament.logo_card = tournament.logo
            else:
                tournament.logo_card = False

    def _slug_taken(self, slug, exclude_ids):
        """True when any tournament, active or archived, already has this slug."""
        domain = [('slug', '=', slug)]
        if exclude_ids:
            domain.append(('id', 'not in', exclude_ids))
        return bool(self.sudo().with_context(active_test=False).search_count(domain))

    def _unique_slug(self, base, exclude_ids=None, reserved=None):
        """Plain slug, or base-1, base-2, … when that slug is already used."""
        base = (base or '').strip('-') or 'tournament'
        exclude_ids = [i for i in (exclude_ids or []) if isinstance(i, int)]
        reserved = reserved if reserved is not None else set()
        candidate = base
        n = 1
        while candidate in reserved or self._slug_taken(candidate, exclude_ids):
            candidate = '%s-%d' % (base, n)
            n += 1
            if n > 10000:
                break
        return candidate

    @api.depends('name')
    def _compute_slug(self):
        reserved = set()
        for rec in self:
            base = _slugify(rec.name or '')
            origin = rec._origin
            exclude_ids = [origin.id] if origin and isinstance(origin.id, int) else []
            current = (origin.slug or '') if exclude_ids else ''
            suffix = current[len(base) + 1:] if base and current.startswith(base + '-') else ''
            same_name = current == base or (suffix.isdigit() and current == '%s-%s' % (base, int(suffix)))
            if (
                same_name
                and current not in reserved
                and not self._slug_taken(current, exclude_ids)
            ):
                slug = current
            else:
                slug = self._unique_slug(base, exclude_ids=exclude_ids, reserved=reserved)
            rec.slug = slug
            reserved.add(slug)

    @api.depends('slug', 'player_appearance_algorithm', 'auction_rule_ids')
    def _compute_urls(self):
        # Both URL fields share one get_param() call to avoid two DB hits per form load.
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        db_name = self.env.cr.dbname
        for rec in self:
            if rec.slug:
                rec.registration_url = '{}/{}/{}/player/register'.format(base_url, db_name, rec.slug)
                rec.admin_registration_url = '{}/{}/{}/player/register/admin'.format(
                    base_url, db_name, rec.slug)
            else:
                rec.registration_url = '{}/{}/player/register'.format(base_url, db_name)
                rec.admin_registration_url = False

            # Projector is only useful once team auction rules exist.
            if rec.slug and rec.auction_rule_ids:
                rec.projector_url = '{}/{}/auction/projector/{}/'.format(base_url, db_name, rec.slug)
                rec.youtube_overlay_url = '{}/{}/auction/yt-overlay/{}/'.format(
                    base_url, db_name, rec.slug)
                rec.youtube_watch_url = '{}/{}/{}/auction/watch'.format(
                    base_url, db_name, rec.slug)
            else:
                rec.projector_url = False
                rec.youtube_overlay_url = False
                rec.youtube_watch_url = False

            # Public live board — shareable with outsiders (no auction-rules gate)
            if rec.slug:
                rec.live_board_url = '{}/{}/{}/auction/live-board'.format(
                    base_url, db_name, rec.slug)
            else:
                rec.live_board_url = False

            if rec.slug:
                rec.payment_tracker_url = '{}/{}/{}/auction/payment-marker'.format(base_url, db_name, rec.slug)
            else:
                rec.payment_tracker_url = False

            if rec.slug:
                rec.bid_summary_url = '{}/{}/{}/auction/show/team/balance'.format(
                    base_url, db_name, rec.slug)
                rec.squad_view_url = '{}/{}/{}/auction/squad'.format(
                    base_url, db_name, rec.slug)
            else:
                rec.bid_summary_url = False
                rec.squad_view_url = False

    def get_slug_url_catalog(self, slug=None):
        """Public URLs derived from a tournament slug (registration, live, projector)."""
        self.ensure_one()
        slug = (slug if slug is not None else self.slug or '').strip()
        base = (self.env['ir.config_parameter'].sudo().get_param('web.base.url', '') or '').rstrip('/')
        db_name = self.env.cr.dbname
        if not slug:
            return []
        prefix = '{}/{}/{}'.format(base, db_name, slug)
        return [
            {
                'name': _('Player Registration'),
                'url': '{}/player/register'.format(prefix),
                'detail': _('Players use this link (and any QR / WhatsApp share) to register.'),
            },
            {
                'name': _('Organiser Registration'),
                'url': '{}/player/register/admin'.format(prefix),
                'detail': _('Organiser registration page unlocked with the tournament code.'),
            },
            {
                'name': _('Live Board'),
                'url': '{}/auction/live-board'.format(prefix),
                'detail': _('Public live auction board shared with spectators.'),
            },
            {
                'name': _('Projector'),
                'url': '{}/{}/auction/projector/{}/'.format(base, db_name, slug),
                'detail': _('Audience projector screen. Update venue browsers after rename.'),
            },
            {
                'name': _('Watch (YouTube)'),
                'url': '{}/auction/watch'.format(prefix),
                'detail': _('Public watch page with stream overlay.'),
            },
            {
                'name': _('YouTube Overlay (OBS)'),
                'url': '{}/{}/auction/yt-overlay/{}/'.format(base, db_name, slug),
                'detail': _('OBS browser source. Must be updated in OBS after rename.'),
            },
            {
                'name': _('Bid Summary'),
                'url': '{}/auction/show/team/balance'.format(prefix),
                'detail': _('Team purse / bid summary screen.'),
            },
            {
                'name': _('Squad View'),
                'url': '{}/auction/squad'.format(prefix),
                'detail': _('Full-screen team squad board for a TV or projector.'),
            },
            {
                'name': _('Payment Tracker'),
                'url': '{}/auction/payment-marker'.format(prefix),
                'detail': _('Payment marker / tracker page.'),
            },
        ]

    def read(self, fields=None, load='_classic_read'):
        # The navbar Active Tournament scopes teams and tiers. Opening a
        # different organizer tournament must still load that tournament's
        # own teams and tiers, otherwise Set Auction Rules has nothing to copy.
        if (
            len(self) == 1
            and self.id
            and not self.env.context.get('auction_reading_tournament')
        ):
            self = self.with_context(
                auction_reading_tournament=True,
                default_tournament_id=self.id,
                active_model='auction.tournament',
                active_id=self.id,
                active_ids=[self.id],
            )
        return super().read(fields=fields, load=load)

    def _rule_tiers(self):
        """Non-icon tiers used to prefill Set Auction Rules.

        Skips the navbar tournament scope. Tiers configured on this
        tournament stay visible here even when another tournament is active.
        """
        self.ensure_one()
        return self.env['auction.player.tier'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).search([
            ('tournament_id', '=', self.id),
            ('is_an_icon_tier', '=', False),
        ])

    @api.depends('team_ids')
    def _compute_has_teams(self):
        for rec in self:
            rec.has_teams = bool(rec.team_ids)

    @api.depends('auction_rule_ids')
    def _compute_has_auction_rules(self):
        Auction = self.env['auction.auction'].sudo()
        counts = {}
        ids = [rec.id for rec in self if rec.id]
        if ids:
            grouped = Auction.read_group(
                [('tournament_id', 'in', ids), ('active', '=', True)],
                ['tournament_id'],
                ['tournament_id'],
            )
            counts = {
                row['tournament_id'][0]: row['tournament_id_count']
                for row in grouped if row.get('tournament_id')
            }
        for rec in self:
            rec.has_auction_rules = bool(counts.get(rec.id))

    def has_auction_rules_ready(self):
        """True when this tournament has at least one auction.auction rule row."""
        self.ensure_one()
        return bool(self.env['auction.auction'].sudo().search_count([
            ('tournament_id', '=', self.id),
        ]))

    @api.depends('tournament_date_ids.date', 'tournament_date', 'tournament_dates')
    def _compute_tournament_date_display(self):
        for rec in self:
            rec.tournament_date_display = rec.format_tournament_dates()

    @api.depends('tournament_date_ids.date', 'tournament_date', 'tournament_dates')
    def _compute_tournament_date_kanban(self):
        for rec in self:
            rec.tournament_date_kanban = rec.format_tournament_date_range()

    def _parse_tournament_dates_char(self, value=None):
        """Parse comma-separated ISO dates from tournament_dates Char field."""
        self.ensure_one()
        raw = value if value is not None else (self.tournament_dates or '')
        dates = []
        seen = set()
        for part in str(raw).split(','):
            part = (part or '').strip()
            if not part or part in seen:
                continue
            try:
                date_val = fields.Date.to_date(part)
            except Exception:
                continue
            seen.add(part)
            dates.append(date_val)
        return sorted(dates)

    def _tournament_dates_to_char(self, dates):
        return ','.join(fields.Date.to_string(d) for d in sorted(d for d in dates if d))

    def _iter_tournament_dates(self):
        """Sorted unique tournament dates from lines, CSV, or the single date."""
        self.ensure_one()
        dates = sorted(d for d in self.tournament_date_ids.mapped('date') if d)
        if not dates:
            dates = self._parse_tournament_dates_char()
        if not dates and self.tournament_date:
            dates = [self.tournament_date]
        return dates

    def format_tournament_dates(self, fmt='%d %b %Y', joiner=' & '):
        """Return a human-readable label for one or more tournament dates."""
        self.ensure_one()
        dates = self._iter_tournament_dates()
        if not dates:
            return ''
        if len(dates) == 1:
            return dates[0].strftime(fmt)
        consecutive = all((dates[i] - dates[i - 1]).days == 1 for i in range(1, len(dates)))
        if consecutive:
            first, last = dates[0], dates[-1]
            if first.month == last.month and first.year == last.year:
                return '{} – {}'.format(first.strftime('%d'), last.strftime(fmt))
            return '{} – {}'.format(first.strftime(fmt), last.strftime(fmt))
        return joiner.join(d.strftime(fmt) for d in dates)

    def format_tournament_date_range(self, fmt='%d %b %Y'):
        """Kanban label: one date, or smallest date - largest date."""
        self.ensure_one()
        dates = self._iter_tournament_dates()
        if not dates:
            return ''
        if len(dates) == 1:
            return dates[0].strftime(fmt)
        return '{} - {}'.format(dates[0].strftime(fmt), dates[-1].strftime(fmt))

    def format_player_card_dates(self):
        """Compact date line for player-card footers (fits 5–10 dates)."""
        self.ensure_one()
        dates = self._iter_tournament_dates()
        if not dates:
            return ''
        if len(dates) == 1:
            return dates[0].strftime('%d %b %Y')
        consecutive = all((dates[i] - dates[i - 1]).days == 1 for i in range(1, len(dates)))
        if consecutive:
            first, last = dates[0], dates[-1]
            if first.year == last.year and first.month == last.month:
                return '{}–{}'.format(first.strftime('%d'), last.strftime('%d %b %Y'))
            if first.year == last.year:
                return '{} – {}'.format(first.strftime('%d %b'), last.strftime('%d %b %Y'))
            return '{} – {}'.format(first.strftime('%d %b %Y'), last.strftime('%d %b %Y'))

        groups = []
        current = [dates[0]]
        for date_val in dates[1:]:
            prev = current[-1]
            if date_val.year == prev.year and date_val.month == prev.month:
                current.append(date_val)
            else:
                groups.append(current)
                current = [date_val]
        groups.append(current)

        def _day_runs(month_dates):
            runs = []
            start = prev = month_dates[0]
            for date_val in month_dates[1:]:
                if (date_val - prev).days == 1:
                    prev = date_val
                    continue
                runs.append((start, prev))
                start = prev = date_val
            runs.append((start, prev))
            bits = []
            for first, last in runs:
                if first == last:
                    bits.append(first.strftime('%d'))
                else:
                    bits.append('{}–{}'.format(first.strftime('%d'), last.strftime('%d')))
            return ', '.join(bits)

        years = {group[0].year for group in groups}
        parts = []
        for group in groups:
            days = _day_runs(group)
            month = group[0].strftime('%b')
            if len(years) == 1:
                parts.append('{} {}'.format(days, month))
            else:
                parts.append('{} {} {}'.format(days, month, group[0].year))
        if len(years) == 1:
            return '{} {}'.format(' · '.join(parts), dates[0].strftime('%Y'))
        return ' · '.join(parts)

    def _sync_tournament_date_from_lines(self):
        """Keep tournament_date + tournament_dates in sync with date lines."""
        if self.env.context.get('skip_tournament_date_sync'):
            return
        for rec in self:
            dates = sorted(d for d in rec.tournament_date_ids.mapped('date') if d)
            earliest = dates[0] if dates else False
            dates_char = rec._tournament_dates_to_char(dates) or False
            vals = {}
            if rec.tournament_date != earliest:
                vals['tournament_date'] = earliest
            if (rec.tournament_dates or False) != dates_char:
                vals['tournament_dates'] = dates_char
            if vals:
                super(AuctionTournament, rec).with_context(
                    skip_tournament_date_sync=True
                ).write(vals)

    def _sync_date_lines_from_dates_char(self):
        """Rebuild date lines from the tournament_dates Char field."""
        DateLine = self.env['auction.tournament.date'].sudo().with_context(
            skip_tournament_date_sync=True,
            auction_skip_tournament_security=True,
        )
        for rec in self:
            wanted = set(rec._parse_tournament_dates_char())
            existing = {line.date: line for line in rec.tournament_date_ids}
            to_unlink = [line.id for date_val, line in existing.items() if date_val not in wanted]
            if to_unlink:
                DateLine.browse(to_unlink).unlink()
            for date_val in wanted:
                if date_val not in existing:
                    DateLine.create({
                        'tournament_id': rec.id,
                        'date': date_val,
                    })
            # Sync earliest date without re-entering char→lines sync
            earliest = min(wanted) if wanted else False
            dates_char = rec._tournament_dates_to_char(wanted) or False
            vals = {}
            if rec.tournament_date != earliest:
                vals['tournament_date'] = earliest
            if (rec.tournament_dates or False) != dates_char:
                vals['tournament_dates'] = dates_char
            if vals:
                super(AuctionTournament, rec).with_context(
                    skip_tournament_date_sync=True
                ).write(vals)

    def _ensure_tournament_date_line(self, date_val):
        """Create/update a single date line when only tournament_date is written."""
        self.ensure_one()
        if not date_val:
            if self.tournament_dates:
                self.with_context(skip_tournament_date_sync=True).write({
                    'tournament_dates': False,
                })
                self._sync_date_lines_from_dates_char()
            return
        iso = fields.Date.to_string(date_val)
        current = self._parse_tournament_dates_char()
        if len(current) <= 1:
            self.with_context(skip_tournament_date_sync=True).write({
                'tournament_dates': iso,
            })
            self._sync_date_lines_from_dates_char()
        elif date_val not in current:
            current.append(date_val)
            self.with_context(skip_tournament_date_sync=True).write({
                'tournament_dates': self._tournament_dates_to_char(current),
            })
            self._sync_date_lines_from_dates_char()

    def init(self):
        """Schema self-heal + legacy tournament date migration.

        ``show_registration_capacity`` is created here so production can pick it
        up on registry/restart without requiring ``-u`` module upgrade.
        """
        cr = self.env.cr
        self._ensure_show_registration_capacity_column()
        self._ensure_registered_list_privacy_columns()
        self._ensure_registration_cta_visibility_columns()
        self._ensure_player_address_required_column()
        self._ensure_player_contact_unique_column()
        self._ensure_youtube_url_column()

        # Migrate legacy single tournament_date values into date lines + char.
        cr.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_name = 'auction_tournament_date'
            )
        """)
        if not cr.fetchone()[0]:
            return
        cr.execute("""
            INSERT INTO auction_tournament_date
                (tournament_id, date, create_uid, write_uid, create_date, write_date)
            SELECT t.id, t.tournament_date, 1, 1,
                   (now() AT TIME ZONE 'UTC'), (now() AT TIME ZONE 'UTC')
              FROM auction_tournament t
             WHERE t.tournament_date IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1 FROM auction_tournament_date d
                     WHERE d.tournament_id = t.id
               )
        """)
        cr.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'auction_tournament'
                  AND column_name = 'tournament_dates'
            )
        """)
        if not cr.fetchone()[0]:
            return
        cr.execute("""
            UPDATE auction_tournament t
               SET tournament_dates = sub.dates
              FROM (
                    SELECT tournament_id,
                           string_agg(to_char(date, 'YYYY-MM-DD'), ',' ORDER BY date) AS dates
                      FROM auction_tournament_date
                     GROUP BY tournament_id
                   ) sub
             WHERE t.id = sub.tournament_id
               AND (t.tournament_dates IS NULL OR t.tournament_dates = '')
        """)

    def _ensure_show_registration_capacity_column(self):
        """Create missing column without module upgrade (hot-deploy / restart)."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1
              FROM information_schema.columns
             WHERE table_name = 'auction_tournament'
               AND column_name = 'show_registration_capacity'
        """)
        if cr.fetchone():
            return
        cr.execute("""
            ALTER TABLE auction_tournament
                ADD COLUMN show_registration_capacity boolean
                DEFAULT TRUE
        """)
        cr.execute("""
            UPDATE auction_tournament
               SET show_registration_capacity = TRUE
             WHERE show_registration_capacity IS NULL
        """)

    def _ensure_registration_cta_visibility_columns(self):
        """Create registration CTA visibility flags without requiring -u on deploy."""
        cr = self.env.cr
        specs = (
            ('show_registered_players', True),
            ('show_registration_icon_players', False),
        )
        for col, default_on in specs:
            cr.execute("""
                SELECT 1
                  FROM information_schema.columns
                 WHERE table_name = 'auction_tournament'
                   AND column_name = %s
            """, (col,))
            if cr.fetchone():
                continue
            default_sql = 'TRUE' if default_on else 'FALSE'
            cr.execute("""
                ALTER TABLE auction_tournament
                    ADD COLUMN {} boolean
                    DEFAULT {}
            """.format(col, default_sql))
            cr.execute("""
                UPDATE auction_tournament
                   SET {} = {}
                 WHERE {} IS NULL
            """.format(col, default_sql, col))

    def _ensure_registered_list_privacy_columns(self):
        """Create public-roster privacy flags without requiring -u on deploy."""
        cr = self.env.cr
        for col in ('expose_registered_org_id', 'expose_registered_address'):
            cr.execute("""
                SELECT 1
                  FROM information_schema.columns
                 WHERE table_name = 'auction_tournament'
                   AND column_name = %s
            """, (col,))
            if cr.fetchone():
                continue
            cr.execute("""
                ALTER TABLE auction_tournament
                    ADD COLUMN %s boolean DEFAULT FALSE
            """ % col)
            cr.execute("""
                UPDATE auction_tournament
                   SET %s = FALSE
                 WHERE %s IS NULL
            """ % (col, col))

    def _ensure_player_address_required_column(self):
        """Create player_address_required without requiring -u on deploy."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1
              FROM information_schema.columns
             WHERE table_name = 'auction_tournament'
               AND column_name = 'player_address_required'
        """)
        if cr.fetchone():
            return
        cr.execute("""
            ALTER TABLE auction_tournament
                ADD COLUMN player_address_required boolean
                DEFAULT FALSE
        """)
        cr.execute("""
            UPDATE auction_tournament
               SET player_address_required = FALSE
             WHERE player_address_required IS NULL
        """)

    def _ensure_player_contact_unique_column(self):
        """Create player_contact_unique without requiring -u on deploy."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1
              FROM information_schema.columns
             WHERE table_name = 'auction_tournament'
               AND column_name = 'player_contact_unique'
        """)
        if cr.fetchone():
            return
        cr.execute("""
            ALTER TABLE auction_tournament
                ADD COLUMN player_contact_unique boolean
                DEFAULT FALSE
        """)
        cr.execute("""
            UPDATE auction_tournament
               SET player_contact_unique = FALSE
             WHERE player_contact_unique IS NULL
        """)

    def _ensure_youtube_url_column(self):
        """Create youtube_url without requiring -u on deploy."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1
              FROM information_schema.columns
             WHERE table_name = 'auction_tournament'
               AND column_name = 'youtube_url'
        """)
        if cr.fetchone():
            return
        cr.execute("""
            ALTER TABLE auction_tournament
                ADD COLUMN youtube_url varchar
        """)

    def _ensure_live_snapshot_seq_column(self):
        """Create live_snapshot_seq without requiring -u on every deploy."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1
              FROM information_schema.columns
             WHERE table_name = 'auction_tournament'
               AND column_name = 'live_snapshot_seq'
        """)
        if cr.fetchone():
            return
        cr.execute("""
            ALTER TABLE auction_tournament
                ADD COLUMN live_snapshot_seq integer
                DEFAULT 0
        """)
        cr.execute("""
            UPDATE auction_tournament
               SET live_snapshot_seq = 0
             WHERE live_snapshot_seq IS NULL
        """)

    def _register_hook(self):
        super()._register_hook()
        # Self-heal on every registry load (restart without -u).
        # Savepoint so a prior hook's swallowed SQL error cannot 500 the registry.
        try:
            with self.env.cr.savepoint():
                self._ensure_show_registration_capacity_column()
                self._ensure_registered_list_privacy_columns()
                self._ensure_registration_cta_visibility_columns()
                self._ensure_player_address_required_column()
                self._ensure_player_contact_unique_column()
                self._ensure_youtube_url_column()
                self._ensure_live_snapshot_seq_column()
        except Exception:
            _logger.warning(
                'auction.tournament schema self-heal skipped (transaction already aborted?)',
                exc_info=True,
            )

    def set_dice_state(self, state, number=0):
        """Broadcast dice state to the projector.

        Uses a narrow SQL update with short retries so concurrent tournament
        writes (sell/unsold stamp, etc.) do not fail the dice roll with
        ``could not serialize access due to concurrent update``.
        """
        valid = {'idle', 'rolling', 'result'}
        if state not in valid:
            state = 'idle'
        number = int(number or 0)
        ids = tuple(self.ids)
        if not ids:
            return True
        uid = self.env.uid or 1
        for attempt in range(6):
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute(
                        """
                        UPDATE auction_tournament
                           SET dice_state = %s,
                               dice_result = %s,
                               write_uid = %s,
                               write_date = (now() AT TIME ZONE 'UTC')
                         WHERE id IN %s
                        """,
                        (state, number, uid, ids),
                    )
                self.invalidate_cache(['dice_state', 'dice_result'])
                # Raw SQL bypasses ORM write(); still dirty projector snapshots.
                from odoo.addons.auction_module.models.auction_live_snapshot_mixin import (
                    mark_tournament_dirty,
                )
                mark_tournament_dirty(self.env, ids, ('pj',))
                return True
            except OperationalError as err:
                msg = str(err).lower()
                if 'could not serialize' not in msg and 'deadlock' not in msg:
                    raise
                if attempt >= 5:
                    _logger.warning(
                        'set_dice_state(%s, %s) skipped after concurrent '
                        'updates on tournament %s: %s',
                        state, number, ids, err,
                    )
                    return False
                time.sleep(0.05 * (attempt + 1))
        return False

    def _assert_tournament_type_available(self, tournament_type):
        """Kept so create/write callers stay valid. Kabaddi is a supported sport."""
        return

    # Effective date shown on the public privacy policy page — bump when policy text changes.
    CONTACT_UNMASK_PRIVACY_POLICY_VERSION = '21 July 2026'

    def _assert_expose_player_contact_privacy(self, vals, creating=False):
        """Block enabling contact unmask unless privacy agreement was just recorded."""
        if not vals.get('expose_player_contact'):
            return
        if self.env.context.get('expose_contact_privacy_ack'):
            return
        if creating:
            raise UserError(_(
                "Unmasking player contact numbers requires accepting the privacy policy. "
                "Leave this disabled when creating the tournament, then enable it from "
                "Tournament Master using “Agree & Unmask Contacts”."
            ))
        enabling_recs = self.filtered(lambda t: not t.expose_player_contact)
        if enabling_recs:
            raise UserError(_(
                "Unmasking player contact numbers requires accepting the privacy policy. "
                "Use the “Agree & Unmask Contacts” button to review and accept before enabling."
            ))

    def action_open_expose_contact_privacy_wizard(self):
        """Open the privacy-agreement wizard required to unmask player contacts."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Privacy Policy — Unmask Player Contact'),
            'res_model': 'auction.expose.contact.privacy.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }

    def action_remask_player_contact(self):
        """Turn contact unmasking off (keeps the privacy agreement audit stamp)."""
        self.write({'expose_player_contact': False})
        return True

    @api.model
    def create(self, vals):
        self._assert_tournament_type_available(vals.get('tournament_type'))
        self._assert_expose_player_contact_privacy(vals, creating=True)
        if not vals.get('tournament_code'):
            vals['tournament_code'] = _generate_tournament_code(self.env)
        if not vals.get('point_unit_id'):
            unit = self.env['auction.point.unit'].default_unit()
            if unit:
                vals['point_unit_id'] = unit.id
        if not vals.get('logo'):
            vals['logo'] = _get_default_tournament_logo(self)
        if vals.get('player_appearance_algorithm', 'random') == 'random':
            vals.setdefault('player_drawer_mode', 'automatic')
        # Prefer char multi-dates; fall back to single tournament_date
        if vals.get('tournament_dates') and not vals.get('tournament_date'):
            try:
                parsed = []
                for part in str(vals['tournament_dates']).split(','):
                    part = part.strip()
                    if part:
                        parsed.append(fields.Date.to_date(part))
                if parsed:
                    vals['tournament_date'] = min(parsed)
            except Exception:
                pass
        date_val = vals.get('tournament_date')
        dates_char = vals.get('tournament_dates')
        record = super().create(vals)
        if dates_char:
            record._sync_date_lines_from_dates_char()
        elif date_val and not record.tournament_date_ids:
            record._ensure_tournament_date_line(date_val)
        elif record.tournament_date_ids:
            record._sync_tournament_date_from_lines()
        record._ensure_default_tier()
        # Phase 2B: slug→tid Redis map (fail-open; never break create)
        try:
            if record.slug:
                from odoo.addons.auction_module.services import auction_redis_service as redis_svc
                redis_svc.set_slug_tid(self.env, record.slug, record.id)
        except Exception:
            _logger.debug('auction redis slug map on create skipped', exc_info=True)
        return record

    def _ac_sync_redis_slug_map(self, old_slugs=None):
        """Best-effort Redis slug→tid update. Never raises into auction writes."""
        try:
            from odoo.addons.auction_module.services import auction_redis_service as redis_svc
            old_slugs = old_slugs or {}
            for rec in self:
                if not rec.slug:
                    continue
                redis_svc.set_slug_tid(
                    self.env, rec.slug, rec.id, old_slug=old_slugs.get(rec.id),
                )
        except Exception:
            _logger.debug('auction redis slug map sync failed', exc_info=True)

    @api.model
    def action_backfill_redis_slug_map(self):
        """Populate ac:{db}:slug:{slug}:tid for all tournaments with a slug.

        Safe to call from shell / upgrade. Redis down → no-op, never fails auction.
        """
        tournaments = self.sudo().search([('slug', '!=', False)])
        n = 0
        for t in tournaments:
            try:
                from odoo.addons.auction_module.services import auction_redis_service as redis_svc
                if redis_svc.set_slug_tid(self.env, t.slug, t.id):
                    n += 1
            except Exception:
                _logger.debug('slug backfill skip tid=%s', t.id, exc_info=True)
        _logger.info('auction redis slug map backfill wrote %s mappings', n)
        return n

    def unlink(self):
        slugs = {rec.id: rec.slug for rec in self if rec.slug}
        res = super().unlink()
        try:
            from odoo.addons.auction_module.services import auction_redis_service as redis_svc
            for slug in slugs.values():
                redis_svc.delete_slug_tid(self.env, slug)
        except Exception:
            _logger.debug('auction redis slug map unlink cleanup failed', exc_info=True)
        return res

    def copy(self, default=None):
        default = dict(default or {})
        default.setdefault('expose_player_contact', False)
        default.setdefault('expose_player_contact_privacy_agreed', False)
        default.setdefault('expose_player_contact_agreed_user_id', False)
        default.setdefault('expose_player_contact_agreed_date', False)
        default.setdefault('expose_player_contact_policy_version', False)
        default.setdefault('expose_registered_org_id', False)
        default.setdefault('expose_registered_address', False)
        default.setdefault('player_address_required', False)
        default.setdefault('player_contact_unique', False)
        default.setdefault('show_registered_players', True)
        default.setdefault('show_registration_icon_players', False)
        default.setdefault('publish_registration_on_website', False)
        default.setdefault('publish_live_board_on_website', False)
        new = super().copy(default)
        new._ensure_default_tier()
        return new

    def _ensure_default_tier(self):
        """Create a linked DEFAULT tier when the tournament has none yet."""
        Tier = self.env['auction.player.tier'].sudo()
        for tournament in self:
            exists = Tier.search([
                ('tournament_id', '=', tournament.id),
                ('name', '=ilike', 'DEFAULT'),
            ], limit=1)
            if exists:
                continue
            Tier.create({
                'name': 'DEFAULT',
                'description': 'Default player tier',
                'color': '#3498db',
                'tournament_id': tournament.id,
            })

    @api.model
    def _ensure_default_point_units(self):
        """Assign the master PTS unit to every tournament that has none."""
        unit = self.env['auction.point.unit'].default_unit()
        if not unit:
            return True
        missing = self.sudo().search([('point_unit_id', '=', False)])
        if missing:
            # Bypass non-admin write restrictions during module data load.
            missing.sudo().write({'point_unit_id': unit.id})
        return True

    def get_point_unit(self):
        """Return the tournament's point unit, falling back to PTS."""
        self.ensure_one()
        return self.point_unit_id or self.env['auction.point.unit'].default_unit()

    def format_points(self, amount, use_locale=True, for_pdf=False):
        """Format a numeric player/purse value with the tournament unit."""
        self.ensure_one()
        unit = self.get_point_unit()
        if not unit:
            try:
                num = int(amount or 0)
            except (TypeError, ValueError):
                num = 0
            num_str = '{:,}'.format(num) if use_locale else str(num)
            return '%s PTS' % num_str
        return unit.format_value(amount, use_locale=use_locale, for_pdf=for_pdf)

    def format_points_pdf(self, amount, use_locale=True):
        """PDF formatter: Unicode symbols as HTML entities + DejaVu font."""
        return self.format_points(amount, use_locale=use_locale, for_pdf=True)

    def get_point_unit_js(self):
        """JS-ready dict for live boards and consoles."""
        self.ensure_one()
        unit = self.get_point_unit()
        if not unit:
            return {
                'id': False,
                'name': 'Points',
                'symbol': 'PTS',
                'position': 'after',
                'with_space': True,
            }
        return unit.to_js_dict()

    def get_point_unit_js_json(self):
        """JSON string safe to embed in a &lt;script&gt; tag."""
        self.ensure_one()
        return json.dumps(self.get_point_unit_js())

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'point_unit_id' in fields_list and not res.get('point_unit_id'):
            unit = self.env['auction.point.unit'].default_unit()
            if unit:
                res['point_unit_id'] = unit.id
        return res

    def write(self, vals):
        """Restrict non-admin users to only modifying operational/balance fields.

        sudo() calls (env.su=True) bypass this check entirely — internal model
        methods that use sudo() must never be blocked here.
        """
        if 'tournament_type' in vals:
            self._assert_tournament_type_available(vals.get('tournament_type'))
        self._assert_expose_player_contact_privacy(vals, creating=False)
        if (not self.env.su
                and not self.env.user.has_group('auction_module.group_auction_group_admin')):
            _ALLOWED = {
                # poster setup: name and the fields the organiser still fills
                'name', 'description', 'organizer_name', 'organizer_contact',
                'max_registrations',
                # tournament venue (city / location + auction hall)
                'venue', 'auction_date', 'auction_venue',
                'tournament_dates', 'tournament_date',
                # team balance & payment config
                'team_max_points', 'payment_qr_image', 'payment_instruction',
                'payment_proof_required',
                'need_id_card', 'id_card_front_required', 'id_card_back_required',
                'show_football_age', 'show_football_work_rate', 'show_football_height',
                'show_football_weight', 'show_football_playing_style', 'show_football_strength',
                # YouTube overlay / watch embed
                'youtube_url',
                # tournament poster on the registration page
                'poster_image',
                'social_share_image',
                # contact unmask (wizard + remask button)
                'expose_player_contact',
                'expose_player_contact_privacy_agreed',
                'expose_player_contact_agreed_user_id',
                'expose_player_contact_agreed_date',
                'expose_player_contact_policy_version',
                # live-board stamp — written during SOLD / UNSOLD / NEXT-PLAYER
                'stamp_player_id', 'stamp_state', 'stamp_expires_at', 'celebration_until',
                # live-board controls
                'live_board_active', 'break_time_active', 'live_board_code_protected',
                'break_duration_minutes',
                'live_bid_sound', 'sold_coin_sound',
                # dashboard / public tournament mark
                'logo',
                # registration toggle
                'registration_open',
                'player_contact_unique',
                'block_player_cancellation',  # ac_whatsapp
                'publish_registration_on_website',
                'publish_live_board_on_website',
                # dashboard settings timings / jersey / unit
                'sold_display_seconds', 'next_player_countdown',
                'owner_bid_timer_seconds',
                'automatic_sold_unsold',
                'projector_screen_idle_min', 'live_board_screen_idle_min',
                'bid_summary_screen_idle_min',
                'enable_jersey_section', 'enable_track_section', 'point_unit_id',
                'whatsapp_group_link',
                # dice / player-selector
                'dice_state', 'dice_result',
            }
            disallowed = set(vals.keys()) - _ALLOWED
            if disallowed:
                raise UserError(
                    _("You do not have permission to modify: %s")
                    % ', '.join(sorted(disallowed))
                )
        # Declare Complete stops the public live board. Organisers otherwise
        # have to click the tournament Live button after the Thank You screen.
        if vals.get('auction_declared_complete'):
            vals = dict(vals)
            vals['live_board_active'] = False
        # Capture old slugs before write when name/slug may change.
        old_slugs = {}
        if 'name' in vals or 'slug' in vals:
            old_slugs = {rec.id: rec.slug for rec in self}
        # A repeated "break on" must not restart a countdown already running.
        starting_break = self.browse()
        if vals.get('break_time_active'):
            starting_break = self.filtered(lambda t: not t.break_time_active)
        # Live-board flags also refresh gateway meta on next snapshot write;
        # still keep slug map fresh if only slug/name changed.
        res = super().write(vals)
        if starting_break:
            starting_break.sudo().write({'break_started_at': fields.Datetime.now()})
        if old_slugs or 'live_board_active' in vals or 'live_board_code_protected' in vals:
            self._ac_sync_redis_slug_map(old_slugs=old_slugs)
            # If only board flags changed, bump dirty so meta is rewritten.
            if 'live_board_active' in vals or 'live_board_code_protected' in vals:
                try:
                    from odoo.addons.auction_module.models.auction_live_snapshot_mixin import (
                        mark_tournament_dirty,
                    )
                    kinds = set()
                    if 'live_board_active' in vals or 'live_board_code_protected' in vals:
                        kinds.add('lb')
                    if kinds:
                        mark_tournament_dirty(self.env, self.ids, kinds)
                except Exception:
                    _logger.debug('live board flag dirty skipped', exc_info=True)
        if self.env.context.get('skip_tournament_date_sync'):
            return res
        if 'tournament_dates' in vals and 'tournament_date_ids' not in vals:
            self._sync_date_lines_from_dates_char()
        elif 'tournament_date' in vals and 'tournament_date_ids' not in vals and 'tournament_dates' not in vals:
            for rec in self:
                rec._ensure_tournament_date_line(vals.get('tournament_date'))
        # When organizers are assigned, ensure each user has Active Tournament set
        # so record rules / dashboard scoping work (rules use tournament_id + tournament_ids).
        if 'organizer_uids' in vals:
            for tournament in self:
                for user in tournament.organizer_uids:
                    updates = {}
                    if not user.tournament_id:
                        updates['tournament_id'] = tournament.id
                    if tournament not in user.tournament_ids:
                        updates.setdefault('tournament_ids', [])
                        updates['tournament_ids'] = [(4, tournament.id)]
                    if updates:
                        user.with_context(skip_tournament_sync=True).sudo().write(updates)
        return res

    def action_toggle_registration(self):
        """Toggle the registration open/closed state."""
        for rec in self:
            rec.registration_open = not rec.registration_open

    def _auto_open_registration_if_under_limit(self):
        """Re-open registration when live players are back under Max Registrations.

        Same rule as the Remove duplicates wizard: if registration is closed
        and the live count is no longer at the tournament limit, turn it back
        on. Live players are draft, auction, sold, and unsold. A limit of 0
        means unlimited, so a closed registration is opened.
        """
        Player = self.env['auction.team.player'].sudo()
        live_states = ('draft', 'auction', 'sold', 'unsold')
        for tournament in self:
            if not tournament or tournament.registration_open:
                continue
            max_reg = int(tournament.max_registrations or 0)
            if hasattr(tournament, '_saas_effective_max_registrations'):
                max_reg = int(tournament._saas_effective_max_registrations() or 0)
            if max_reg > 0:
                current = Player.search_count([
                    ('tournament_id', '=', tournament.id),
                    ('state', 'in', live_states),
                ])
                if current >= max_reg:
                    continue
            tournament.sudo().write({'registration_open': True})
            user = self.env.user
            if user and not user._is_public() and hasattr(user, 'notify_info'):
                url = tournament.registration_url or ''
                user.notify_info(
                    message='Registration auto-opened.%s' % (
                        ' URL: %s' % url if url else ''),
                    title='Registration Open ✓',
                )

    def _player_state_action(self, state, label):
        """Generic helper — returns an act_window filtered by player state."""
        self.ensure_one()
        ctx = {'default_tournament_id': self.id}
        # A deactivated tournament has archived players; show them so the list
        # matches the stat-button count instead of appearing empty.
        if not self.active:
            ctx['active_test'] = False
        return {
            'type': 'ir.actions.act_window',
            'name': '%s — %s' % (label, self.name),
            'res_model': 'auction.team.player',
            'view_mode': 'tree,form,kanban',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_form').id, 'form'),
                (self.env.ref('auction_module.view_auction_team_player_kanban').id, 'kanban'),
            ],
            'domain': [('tournament_id', '=', self.id), ('state', '=', state)],
            'context': ctx,
        }

    def action_view_registered_players(self):
        return self._player_state_action('draft', 'Registered Players')

    def action_view_auction_players(self):
        action = self._player_state_action('auction', 'In Auction Players')
        action['domain'] = action['domain'] + [
            '|', ('tier_id', '=', False),
            ('tier_id.is_an_icon_tier', '=', False),
        ]
        return action

    def action_view_sold_players(self):
        self.ensure_one()
        ctx = {'default_tournament_id': self.id}
        if not self.active:
            ctx['active_test'] = False
        return {
            'type': 'ir.actions.act_window',
            'name': 'Sold Players — %s' % self.name,
            'res_model': 'auction.team.player',
            'view_mode': 'tree,form,kanban',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_form').id, 'form'),
                (self.env.ref('auction_module.view_auction_team_player_kanban').id, 'kanban'),
            ],
            'domain': [
                ('tournament_id', '=', self.id),
                ('state', '=', 'sold'),
            ] + self.env['auction.team.player']._auction_candidate_domain(),
            'context': ctx,
        }

    def action_open_squad_view(self):
        """Open the per-team sold-player board with purse, squad, and line actions."""
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'auction_module.squad_view',
            'name': _('Squad Modification'),
            'target': 'current',
            'context': {
                'tournament_id': self.id,
                'default_tournament_id': self.id,
            },
            'params': {'tournament_id': self.id},
        }

    def _squad_player_thumb_url(self, player, unique=None):
        """Small backend thumbnail for Squad Modification avatars."""
        if not player:
            return ''
        stamp = unique if unique is not None else (player.write_date or player.id)
        return '/web/image/auction.team.player/%s/photo/128x128?unique=%s' % (
            player.id, stamp,
        )

    def _squad_team_thumb_url(self, team):
        if not team:
            return ''
        return '/web/image/auction.team/%s/logo/64x64?unique=%s' % (
            team.id, team.write_date or team.id,
        )

    def get_squad_view_payload(self):
        """Team cards + sold auction.auction.player rows for Squad View."""
        self.ensure_one()
        auctions = self.env['auction.auction'].search(
            [('tournament_id', '=', self.id)],
            order='id asc',
        )
        auctions.mapped('team_id')
        sale_lines = auctions.mapped('player_ids')
        sale_lines.mapped('player_id')
        teams = []
        sold_total = 0
        for auction in auctions:
            team = auction.team_id
            lines = auction.player_ids.sorted(
                key=lambda line: (line.player_id.sl_no or 0, line.id)
            )
            max_squad = auction.max_players or 0
            now = len(lines)
            purse = auction.total_point or 0
            remaining = auction.remaining_points or 0
            spent = max(0, purse - remaining)
            sold_total += now
            players = []
            for line in lines:
                player = line.player_id
                role = (line.role or player.role or '').strip()
                players.append({
                    'line_id': line.id,
                    'name': (player.name or '').upper(),
                    'sl_no': player.sl_no or 0,
                    'contact': player.contact or '',
                    'role': role.upper(),
                    'points_display': (line.points_display or '').upper(),
                    'photo_url': self._squad_player_thumb_url(
                        player, player.write_date or line.id
                    ) if player else '',
                    'initials': ''.join(
                        part[:1] for part in (player.name or '').split()[:2]
                    ).upper() or '?',
                })
            name = (team.name or auction.display_name or _('Team')).upper()
            teams.append({
                'auction_id': auction.id,
                'team_id': team.id if team else 0,
                'name': name,
                'owner': (auction.manager or '').upper(),
                'logo_url': self._squad_team_thumb_url(team),
                'initials': ''.join(
                    part[:1] for part in name.split()[:2]
                ) or 'TM',
                'squad_now': now,
                'squad_max': max_squad,
                'squad_pct': int(round(100.0 * now / max_squad)) if max_squad else 0,
                'spent_display': self.format_points(spent).upper(),
                'purse_display': (auction.total_point_display or self.format_points(purse)).upper(),
                'spend_pct': int(round(100.0 * spent / purse)) if purse else 0,
                'players': players,
            })
        unsold_rows = []
        Player = self.env['auction.team.player']
        unsold_players = Player.search([
            ('tournament_id', '=', self.id),
            ('state', '=', 'unsold'),
        ] + Player._auction_candidate_domain(), order='sl_no asc, name asc')
        unsold_players.mapped('role')
        for player in unsold_players:
            role = (player.role or '').strip()
            unsold_rows.append({
                'player_id': player.id,
                'name': (player.name or '').upper(),
                'sl_no': player.sl_no or 0,
                'contact': player.contact or '',
                'role': role.upper(),
                'photo_url': self._squad_player_thumb_url(player),
                'initials': ''.join(
                    part[:1] for part in (player.name or '').split()[:2]
                ).upper() or '?',
            })
        return {
            'tournament_id': self.id,
            'tournament_name': (self.name or '').upper(),
            'logo_url': (
                '/web/image/auction.tournament/%s/logo/64x64?unique=%s'
                % (self.id, self.write_date or self.id)
            ) if self.with_context(bin_size=True).logo else '',
            'initials': ''.join(
                part[:1] for part in (self.name or '').split()[:2]
            ).upper() or 'AC',
            'team_count': len(teams),
            'sold_count': sold_total,
            'teams': teams,
            'unsold_count': len(unsold_rows),
            'unsold_players': unsold_rows,
        }

    def action_view_icon_players(self):
        self.ensure_one()
        ctx = {'default_tournament_id': self.id}
        if not self.active:
            ctx['active_test'] = False
        return {
            'type': 'ir.actions.act_window',
            'name': 'Icon Players — %s' % self.name,
            'res_model': 'auction.team.player',
            'view_mode': 'tree,form,kanban',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_form').id, 'form'),
                (self.env.ref('auction_module.view_auction_team_player_kanban').id, 'kanban'),
            ],
            'domain': [
                ('tournament_id', '=', self.id),
                ('icon_player', '=', True),
            ],
            'context': ctx,
        }

    def action_view_unsold_players(self):
        action = self._player_state_action('unsold', 'Unsold Players')
        action['domain'] = action['domain'] + [
            '|', ('tier_id', '=', False),
            ('tier_id.is_an_icon_tier', '=', False),
        ]
        return action

    def action_view_auction_history(self):
        """Open the custom auction-history board for this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'auction_module.auction_history_board',
            'name': _('Auction History — %s') % (self.name or ''),
            'target': 'current',
            'context': {'tournament_id': self.id},
            'params': {'tournament_id': self.id},
        }

    def action_view_deleted_players(self):
        """Open the recycle bin of deleted players for this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Deleted Players — %s') % self.name,
            'res_model': 'auction.team.player.deleted',
            'view_mode': 'kanban,tree,form',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_deleted_kanban').id, 'kanban'),
                (self.env.ref('auction_module.view_auction_team_player_deleted_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_deleted_form').id, 'form'),
            ],
            'domain': [('tournament_id', '=', self.id)],
            'context': {
                'default_tournament_id': self.id,
                'search_default_to_restore': 1,
                'restore_from_tournament': 1,
            },
        }

    def action_restore_all_deleted_players(self):
        """Restore every pending deleted player for this tournament."""
        self.ensure_one()
        pending = self.deleted_player_ids.filtered(lambda r: not r.is_restored)
        if not pending:
            raise UserError(_('There are no deleted players waiting to restore.'))
        return pending.with_context(restore_from_tournament=True).action_restore_player()

    def _tournament_team_count(self):
        """Team count that is not emptied by navbar / record-rule scope."""
        self.ensure_one()
        ctx = {'auction_skip_tournament_security': True}
        if not self.active:
            ctx['active_test'] = False
        return self.env['auction.team'].sudo().with_context(**ctx).search_count([
            ('tournament_id', '=', self.id),
        ])

    def _tournament_team_records(self):
        self.ensure_one()
        ctx = {'auction_skip_tournament_security': True}
        if not self.active:
            ctx['active_test'] = False
        return self.env['auction.team'].sudo().with_context(**ctx).search([
            ('tournament_id', '=', self.id),
        ])

    def action_set_auction_rules(self):
        """Open the Auction Rules wizard scoped to this tournament."""
        self.ensure_one()
        if not self.team_ids and not self._tournament_team_count():
            raise UserError(_(
                'Add at least one team to this tournament before setting auction rules.'
            ))
        if self.has_auction_rules:
            raise UserError(_(
                'Auction rules are already set for this tournament. '
                'Delete all auction rule records, then set them again.'
            ))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Set Auction Rules — %s') % self.name,
            'res_model': 'auction.start.auction',
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
                'active_model': 'auction.tournament',
                'active_id': self.id,
                'active_ids': [self.id],
            },
        }

    def action_view_auction_rules(self):
        """Open the auction (team rule) records belonging to this tournament."""
        self.ensure_one()
        if not self.team_ids and not self._tournament_team_count():
            raise UserError(_(
                'Add at least one team to this tournament before viewing auction rules.'
            ))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Auction Rules — %s') % self.name,
            'res_model': 'auction.auction',
            'view_mode': 'kanban,tree,form',
            'views': [
                (self.env.ref('auction_module.view_auction_auction_kanban').id, 'kanban'),
                (self.env.ref('auction_module.view_auction_auction_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_auction_form').id, 'form'),
            ],
            'domain': [('tournament_id', '=', self.id)],
            'context': {'default_tournament_id': self.id},
        }

    def _top_bid_pool(self, tier=None):
        """Sold sales for a top-bid sheet, highest first.

        Overall leaves out the icon tier. A tier sheet is only that tier.
        """
        self.ensure_one()
        lines = self.env['auction.auction.player'].search([
            ('auction_id.tournament_id', '=', self.id),
            ('player_id.state', '=', 'sold'),
            ('points', '>', 0),
        ], order='points desc, id desc')
        picked = self.env['auction.auction.player']
        seen = set()
        for line in lines:
            player = line.player_id
            if not player or player.id in seen:
                continue
            player_tier = player.tier_id
            if tier:
                if player_tier != tier:
                    continue
            elif player_tier and player_tier.is_an_icon_tier:
                continue
            seen.add(player.id)
            picked |= line
        return picked

    def _top_bid_lines(self, tier=None):
        """Highest five sales in this scope. One row per player."""
        return self._top_bid_pool(tier)[:5]

    @staticmethod
    def _top_bid_chip_ink(hex_color):
        """Dark type on the light tier colours, white on the rest."""
        light = {
            '#ffffff', '#f39c12', '#2ecc71', '#e67e22', '#1abc9c', '#f1c40f',
        }
        return '#12243f' if (hex_color or '').lower() in light else '#ffffff'

    def _top_bid_face_crop(self, binary_val, box_w, box_h):
        """Face-centred JPEG that is exactly box_w × box_h.

        The poster slot is this size, so the face cannot slide or get a
        different crop from one player to the next.
        """
        if not binary_val:
            return ''
        try:
            from io import BytesIO
            from PIL import Image, ImageOps
            raw = base64.b64decode(binary_val)
            im = Image.open(BytesIO(raw))
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            im = im.convert('RGB')
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS
            iw, ih = im.size
            if iw < 2 or ih < 2:
                im = im.resize((box_w, box_h), resample)
            else:
                ratio = float(box_w) / float(box_h)
                face = self.env['auction.team.player']._detect_face_box(im)
                if face:
                    x, y, fw, fh = face
                    ax = x + fw / 2.0
                    ay = y + fh / 2.0
                    # Hair above, chin and a little shoulder below.
                    want_h = max(fh / 0.34, ih * 0.42)
                    want_w = want_h * ratio
                    if want_w < fw / 0.46:
                        want_w = fw / 0.46
                        want_h = want_w / ratio
                else:
                    ax = iw / 2.0
                    ay = ih * (0.30 if ih > iw else 0.50)
                    if (iw / float(ih)) >= ratio:
                        want_h = ih * 0.96
                        want_w = want_h * ratio
                    else:
                        want_w = iw * 0.96
                        want_h = want_w / ratio
                if want_w > iw or want_h > ih:
                    if (iw / float(ih)) > ratio:
                        want_h = float(ih)
                        want_w = want_h * ratio
                    else:
                        want_w = float(iw)
                        want_h = want_w / ratio
                left = ax - want_w / 2.0
                top = ay - (0.34 * want_h)
                left = min(max(0.0, left), max(0.0, iw - want_w))
                top = min(max(0.0, top), max(0.0, ih - want_h))
                if face:
                    x, y, fw, fh = face
                    pad_x, pad_y = fw * 0.12, fh * 0.16
                    fx0, fy0 = x - pad_x, y - pad_y
                    fx1, fy1 = x + fw + pad_x, y + fh + fh * 0.28
                    if left > fx0:
                        left = fx0
                    if top > fy0:
                        top = fy0
                    if left + want_w < fx1:
                        left = fx1 - want_w
                    if top + want_h < fy1:
                        top = fy1 - want_h
                    left = min(max(0.0, left), max(0.0, iw - want_w))
                    top = min(max(0.0, top), max(0.0, ih - want_h))
                box = (
                    int(round(left)), int(round(top)),
                    int(round(left + want_w)), int(round(top + want_h)),
                )
                box = (
                    max(0, min(box[0], iw - 1)),
                    max(0, min(box[1], ih - 1)),
                    max(1, min(box[2], iw)),
                    max(1, min(box[3], ih)),
                )
                im = im.crop(box).resize((box_w, box_h), resample)
            out = BytesIO()
            im.save(out, format='JPEG', quality=92, optimize=True)
            return 'data:image/jpeg;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
        except Exception:
            _logger.exception('Top bid photo crop failed')
            return ''

    def _top_bid_logo_uri(self, binary_val):
        try:
            return image_data_uri(binary_val) if binary_val else ''
        except Exception:
            return ''

    @staticmethod
    def _top_bid_initials(name, n=2):
        parts = [p for p in re.split(r'\s+', (name or '').strip()) if p]
        letters = ''.join(p[0] for p in parts[:n]) or (name or 'AC')[:n]
        return letters.upper()

    @staticmethod
    def _top_bid_name_size(name):
        n = len((name or '').strip())
        if n <= 10:
            return 34
        if n <= 14:
            return 30
        if n <= 18:
            return 26
        if n <= 24:
            return 22
        return 18

    @staticmethod
    def _top_bid_points_size(label):
        n = len((label or '').strip())
        if n <= 8:
            return 52
        if n <= 12:
            return 42
        if n <= 16:
            return 34
        return 28

    @classmethod
    def _top_bid_text_width(cls, text, size):
        """Pixel width of uppercase Teko at this size."""
        cache = getattr(cls, '_top_bid_font_cache', None)
        if cache is None:
            cache = {}
            cls._top_bid_font_cache = cache
        font = cache.get(size)
        if font is None:
            import os
            from PIL import ImageFont
            path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                'static', 'src', 'assets', 'fonts', 'Teko-ExtraBold.ttf',
            )
            font = ImageFont.truetype(path, int(size))
            cache[size] = font
        from PIL import Image, ImageDraw
        draw = ImageDraw.Draw(Image.new('RGB', (4, 4)))
        box = draw.textbbox((0, 0), text, font=font)
        return box[2] - box[0]

    @classmethod
    def _top_bid_team_size(cls, name, max_width=400, max_size=22, min_size=13):
        """Largest Teko size that keeps the whole team name inside the bar."""
        text = (name or 'Team').strip().upper() or 'TEAM'
        try:
            width = cls._top_bid_text_width(text, max_size)
        except Exception:
            width = len(text) * max_size * 0.5
        # wkhtml draws this face a little wider than the metric.
        limit = int(max_width * 0.92)
        if width <= limit:
            return max_size
        fitted = int(max_size * limit / float(width))
        return max(min_size, min(max_size, fitted))

    def _top_bid_role(self, player):
        sport = self.tournament_type or 'cricket'
        label = ''
        if sport == 'football' and player.dominant_position_id:
            label = player.dominant_position_id.name or ''
        elif sport == 'kabaddi' and player.kabaddi_role:
            label = dict(player._fields['kabaddi_role'].selection).get(player.kabaddi_role, '')
        elif sport == 'badminton' and player.badminton_category:
            label = dict(player._fields['badminton_category'].selection).get(
                player.badminton_category, '')
        if not label:
            label = (player.role or '').strip()
        return (label or 'Player').upper()

    def _top_bid_brand_svg(self, fill='#FFFFFF'):
        """AuctionChamp wordmark, inked to match the display theme."""
        import os
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'assets', 'images', 'logo.svg',
        )
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                raw = fh.read()
        except Exception:
            _logger.exception('AuctionChamp logo missing')
            return ''
        raw = raw.replace('fill="white"', 'fill="%s"' % (fill or '#FFFFFF'))
        return raw.replace('<svg ', '<svg class="brand-logo" ', 1)

    def _top_bid_palette(self):
        """Same colour pair the live auction display uses for this theme."""
        theme = (self.player_display_template or 'vanilla').strip().lower()
        Player = self.env['auction.team.player']
        paint = dict(Player._CARD_PAINTS.get(theme) or Player._CARD_PAINTS['vanilla'])
        gold_dark = {
            'butterscotch': '#C8960C',
            'cherry': '#9F1239',
            'vanilla': '#8A7D62',
            'pistah': '#2E7D32',
            'blueberry': '#1E3A8A',
            'blackberry': '#4C1D95',
            'lemon': '#8F7400',
            'standard': '#0D47A1',
            'strawberry': '#880E4F',
        }
        paint['gold_dark'] = gold_dark.get(theme, paint['ink'])
        paint['light'] = theme in Player._CARD_LIGHT_THEMES
        paint['key'] = theme
        return paint

    @staticmethod
    def _top_bid_rgb(hex_color):
        h = (hex_color or '#000000').lstrip('#')
        if len(h) == 3:
            h = ''.join(ch * 2 for ch in h)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

    @classmethod
    def _top_bid_mix(cls, a, b, t):
        ar, ag, ab = cls._top_bid_rgb(a)
        br, bg, bb = cls._top_bid_rgb(b)
        t = max(0.0, min(1.0, float(t)))
        return '#%02x%02x%02x' % (
            int(ar + (br - ar) * t),
            int(ag + (bg - ag) * t),
            int(ab + (bb - ab) * t),
        )

    @classmethod
    def _top_bid_base(cls, paint):
        """Theme night colour. Saturated themes darken their own ink; pale ones keep the paper."""
        ink = paint['ink']
        r, g, b = cls._top_bid_rgb(ink)
        mx, mn = max(r, g, b), min(r, g, b)
        sat = 0 if not mx else (mx - mn) / float(mx)
        if sat < 0.28:
            return paint['paper']
        return cls._top_bid_mix(ink, '#000000', 0.62)

    def _top_bid_theme_css(self, paint, night_color=None):
        """Concrete colours for wkhtml. CSS variables are not reliable there.

        A tier sheet passes night_color and the night wash is that tier's
        colour. Overall leaves night_color empty and keeps the theme.
        """
        def rgba(hex_color, alpha):
            r, g, b = self._top_bid_rgb(hex_color)
            return 'rgba(%d,%d,%d,%.2f)' % (r, g, b, alpha)

        if night_color:
            ink = night_color
            bright = self._top_bid_mix(ink, '#ffffff', 0.35)
            base = self._top_bid_mix(ink, '#000000', 0.62)
        else:
            ink = paint['ink']
            bright = paint['bright']
            base = self._top_bid_base(paint)
        panel = self._top_bid_mix(base, ink, 0.34)
        deep = self._top_bid_mix(base, '#000000', 0.28)
        veil = '-webkit-linear-gradient(top, %s 0%%, %s 34%%, %s 100%%)' % (
            rgba(base, 0.72), rgba(base, 0.84), rgba(deep, 0.94))
        flood = '-webkit-linear-gradient(top, %s 0%%, rgba(0,0,0,0) 26%%)' % rgba(bright, 0.55)
        glow = '-webkit-radial-gradient(circle, %s 0%%, rgba(0,0,0,0) 68%%)' % rgba(ink, 0.55)
        return (
            "html,body,.sheet{background:%(base)s;color:#ffffff;}"
            ".veil{background-image:%(veil)s;}"
            ".flood{background-image:%(flood)s;}"
            ".glow{background-image:%(glow)s;}"
            ".hero,.hero-panel,.row{background:%(panel)s;}"
            ".banner-plate{background-color:%(panel)s;background-image:-webkit-linear-gradient(left, %(deep)s 0%%, %(panel)s 55%%, %(deep)s 100%%);}"
            ".hero-photo{background:%(deep)s;}"
            ".hero-ph,.row-ph{background:%(deep)s;color:rgba(255,255,255,.55);}"
            ".tourn,.hero-name,.row-name,.hero-tname,.row-tname{color:#ffffff;}"
            ".season{color:#ffe08a;border-color:#e8c25a;}"
        ) % {
            'base': base,
            'panel': panel,
            'deep': deep,
            'veil': veil,
            'flood': flood,
            'glow': glow,
        }

    def _top_bid_medal_uri(self, metal, number, size=240):
        """Gold, silver, or bronze medal with the rank on the face."""
        cls = type(self)
        cache = getattr(cls, '_top_bid_medal_cache', None)
        if cache is None:
            cache = {}
            cls._top_bid_medal_cache = cache
        key = (metal, int(number), int(size))
        if key in cache:
            return cache[key]
        metals = {
            'gold': {
                'ribbon': (198, 40, 40, 255), 'ribbon2': (122, 20, 28, 255),
                'ring': (122, 78, 12, 255), 'disc': (214, 154, 28, 255),
                'mid': (246, 208, 92, 255), 'hi': (255, 248, 220, 150),
                'ink': (48, 32, 4, 255),
            },
            'silver': {
                'ribbon': (96, 110, 124, 255), 'ribbon2': (58, 68, 80, 255),
                'ring': (120, 130, 142, 255), 'disc': (168, 178, 188, 255),
                'mid': (232, 236, 241, 255), 'hi': (255, 255, 255, 160),
                'ink': (22, 30, 40, 255),
            },
            'bronze': {
                'ribbon': (150, 78, 40, 255), 'ribbon2': (96, 48, 22, 255),
                'ring': (110, 64, 30, 255), 'disc': (184, 106, 48, 255),
                'mid': (224, 156, 98, 255), 'hi': (255, 220, 180, 140),
                'ink': (48, 24, 8, 255),
            },
        }
        spec = metals.get(metal) or metals['gold']
        try:
            import os
            from io import BytesIO
            from PIL import Image, ImageDraw, ImageFont
            scale = 4
            canvas = int(size) * scale
            im = Image.new('RGBA', (canvas, canvas), (0, 0, 0, 0))
            draw = ImageDraw.Draw(im)
            cx = canvas / 2.0
            top = canvas * 0.03
            bot = canvas * 0.42
            draw.polygon([
                (cx - canvas * 0.15, top), (cx - canvas * 0.015, top),
                (cx - canvas * 0.055, bot), (cx - canvas * 0.20, bot),
            ], fill=spec['ribbon'])
            draw.polygon([
                (cx + canvas * 0.015, top), (cx + canvas * 0.15, top),
                (cx + canvas * 0.20, bot), (cx + canvas * 0.055, bot),
            ], fill=spec['ribbon2'])
            radius = canvas * 0.33
            cy = canvas * 0.60
            ring = canvas * 0.028
            draw.ellipse(
                [cx - radius - ring, cy - radius - ring, cx + radius + ring, cy + radius + ring],
                fill=spec['ring'])
            draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=spec['disc'])
            inset = canvas * 0.045
            draw.ellipse(
                [cx - radius + inset, cy - radius + inset, cx + radius - inset, cy + radius - inset],
                fill=spec['mid'])
            shine = Image.new('RGBA', im.size, (0, 0, 0, 0))
            shine_draw = ImageDraw.Draw(shine)
            shine_draw.ellipse(
                [cx - radius * 0.72, cy - radius * 0.78, cx - radius * 0.05, cy - radius * 0.18],
                fill=spec['hi'])
            im = Image.alpha_composite(im, shine)
            draw = ImageDraw.Draw(im)
            draw.ellipse(
                [cx - radius + inset, cy - radius + inset, cx + radius - inset, cy + radius - inset],
                outline=spec['ring'], width=max(2, int(canvas * 0.012)))
            font_path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                'static', 'src', 'assets', 'fonts', 'VarsityTeam-Bold.otf',
            )
            font = ImageFont.truetype(font_path, int(canvas * 0.30))
            text = str(int(number))
            bbox = draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text(
                (cx - tw / 2.0 - bbox[0], cy - th / 2.0 - bbox[1] - canvas * 0.012),
                text, font=font, fill=spec['ink'])
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS
            im = im.resize((int(size), int(size)), resample)
            out = BytesIO()
            im.save(out, format='PNG')
            uri = 'data:image/png;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
        except Exception:
            _logger.exception('Top bid medal render failed')
            uri = ''
        cache[key] = uri
        return uri

    @staticmethod
    def _top_bid_title_size(name):
        n = len((name or '').strip())
        if n <= 16:
            return 52
        if n <= 26:
            return 42
        if n <= 36:
            return 34
        return 26

    @staticmethod
    def _top_bid_desc_size(text):
        n = len((text or '').strip())
        if n <= 42:
            return 20
        if n <= 70:
            return 17
        return 15

    def _top_bid_gavel_uri(self):
        """Small auction gavel beside the Top 5 Bids heading."""
        import os
        from io import BytesIO
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'img', 'wooden_mallet.png',
        )
        try:
            from PIL import Image
            im = Image.open(path).convert('RGBA')
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS
            im.thumbnail((420, 280), resample)
            out = BytesIO()
            im.save(out, format='PNG')
            return 'data:image/png;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
        except Exception:
            _logger.exception('Top bid gavel missing')
            return ''

    def _top_bid_stadium_uri(self):
        import os
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'img', 'top5_stadium_night.jpg',
        )
        try:
            with open(path, 'rb') as fh:
                return 'data:image/jpeg;base64,' + base64.b64encode(fh.read()).decode('ascii')
        except Exception:
            _logger.exception('Top bid stadium background missing')
            return ''

    def _top_bid_logo_box(self, binary_val, size=160):
        """Fit a team logo inside a square so the card does not stretch it."""
        if not binary_val:
            return ''
        try:
            from io import BytesIO
            from PIL import Image
            raw = base64.b64decode(binary_val)
            im = Image.open(BytesIO(raw)).convert('RGBA')
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS
            im.thumbnail((size, size), resample)
            canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
            canvas.paste(im, ((size - im.size[0]) // 2, (size - im.size[1]) // 2), im)
            out = BytesIO()
            canvas.save(out, format='PNG')
            return 'data:image/png;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
        except Exception:
            _logger.exception('Top bid logo fit failed')
            return self._top_bid_logo_uri(binary_val)

    def _top_bid_font_css(self):
        """Embed display fonts so wkhtmltoimage does not fall back to Arial."""
        import os
        base = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'assets', 'fonts',
        )
        faces = (
            ('TBDisplay', 'Teko-ExtraBold.ttf', 'truetype'),
            ('TBStamp', 'BebasNeue-Regular.ttf', 'truetype'),
            ('TBPrice', 'Anton-Regular.ttf', 'truetype'),
            ('TBLabel', 'Oswald-Bold.ttf', 'truetype'),
        )
        css = []
        for family, filename, fmt in faces:
            path = os.path.join(base, filename)
            try:
                with open(path, 'rb') as fh:
                    raw = base64.b64encode(fh.read()).decode('ascii')
            except Exception:
                _logger.exception('Top bid poster font missing: %s', path)
                continue
            mime = 'font/otf' if fmt == 'opentype' else 'font/ttf'
            css.append(
                "@font-face{font-family:'%s';src:url('data:%s;base64,%s') "
                "format('%s');font-weight:normal;font-style:normal;}"
                % (family, mime, raw, fmt)
            )
        return ''.join(css)

    def _top_bid_html_to_jpg(self, html, workdir, binary, width=1080, height=1350):
        import os
        import subprocess
        import uuid
        base = os.path.join(workdir, uuid.uuid4().hex)
        hpath = base + '.html'
        opath = base + '.jpg'
        with open(hpath, 'w', encoding='utf-8') as fh:
            fh.write(html)
        cmd = [
            binary, '--format', 'jpg', '--quality', '92',
            '--width', str(int(width)), '--height', str(int(height)),
            '--disable-smart-width',
            '--enable-local-file-access',
            '--load-error-handling', 'ignore',
            '--load-media-error-handling', 'ignore',
            '--quiet', hpath, opath,
        ]
        try:
            proc = subprocess.run(
                cmd, timeout=120, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired:
            _logger.warning('wkhtmltoimage timed out on a top-bid poster')
            return None
        if not (os.path.exists(opath) and os.path.getsize(opath) > 0):
            _logger.warning(
                'Top bid poster render failed rc=%s stderr=%s',
                proc.returncode,
                (proc.stderr or b'')[-600:].decode('utf-8', 'replace'),
            )
            return None
        with open(opath, 'rb') as fh:
            raw = fh.read()
        return self._top_bid_finish_jpeg(raw, width, height)

    def _top_bid_finish_jpeg(self, raw, tw=1080, th=1350):
        """Crop and stamp an exact JPEG size at 72 DPI."""
        from io import BytesIO
        from PIL import Image
        try:
            resample = Image.Resampling.LANCZOS
        except AttributeError:
            resample = Image.LANCZOS
        im = Image.open(BytesIO(raw)).convert('RGB')
        tw, th = int(tw), int(th)
        w, h = im.size
        if w and h and abs((w / float(h)) - (tw / float(th))) > 0.02:
            target = tw / float(th)
            if (w / float(h)) > target:
                new_w = int(round(h * target))
                left = max(0, (w - new_w) // 2)
                im = im.crop((left, 0, left + new_w, h))
            else:
                new_h = int(round(w / target))
                top = max(0, (h - new_h) // 2)
                im = im.crop((0, top, w, top + new_h))
        if im.size != (tw, th):
            im = im.resize((tw, th), resample)
        out = BytesIO()
        im.save(out, format='JPEG', quality=92, optimize=True, dpi=(72, 72))
        return out.getvalue()

    def action_download_top_bid_posters(self):
        """Open the chooser for an overall sheet, tier sheets, or both."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Top 5 Bid Posters'),
            'res_model': 'auction.top.bid.poster.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def _top_bid_file_part(self, label):
        part = re.sub(r'[^A-Za-z0-9]+', '_', label or 'Overall').strip('_')
        return part or 'Overall'

    def _top_bid_title_parts(self):
        """Split a 'Battle of X' name into eyebrow + main title for the premium header."""
        name = (self.name or 'Tournament').strip()
        m = re.match(r'^(battle\s+of)\s+(.+)$', name, flags=re.IGNORECASE)
        if m:
            return m.group(1).upper(), m.group(2).strip()
        return '', name

    def _top_bid_poster_pil_jpg(self, lines, scope_label, night_color=None):
        """Premium Pillow Top 5 Bids sheet (1080×1350)."""
        from io import BytesIO
        from PIL import Image
        from odoo.addons.auction_module.services import top_bid_poster_pil

        self.ensure_one()
        paint = self._top_bid_palette()
        Player = self.env['auction.team.player']
        eyebrow, title = self._top_bid_title_parts()
        description = (self.description or '').strip()
        # Category sheets: show the tier in the gold ribbon when description is empty.
        ribbon = description
        if night_color and scope_label and scope_label.lower() not in ('overall',):
            ribbon = scope_label if not description else description

        cards = []
        for index, line in enumerate(lines[:5], start=1):
            player = line.player_id
            team = line.auction_id.team_id or player.assigned_team_id
            photo_im = None
            face = None
            raw_photo = player.photo or player.photo_card
            if raw_photo:
                try:
                    photo_im = Image.open(BytesIO(base64.b64decode(raw_photo)))
                    photo_im.load()
                except Exception:
                    photo_im = None
            if photo_im is not None:
                try:
                    face = Player._detect_face_box(photo_im.convert('RGB'))
                except Exception:
                    face = None
            team_logo = None
            if team and team.logo:
                try:
                    team_logo = base64.b64decode(team.logo)
                except Exception:
                    team_logo = team.logo
            cards.append({
                'name': (player.name or 'Player').upper(),
                'role': self._top_bid_role(player),
                'points_display': self.format_points(line.points or 0),
                'team_name': ((team.name if team else '') or 'Team').upper(),
                'team_logo': team_logo,
                'photo': photo_im,
                'face': face,
            })

        return top_bid_poster_pil.render_top_bid_poster({
            'tournament_name': title,
            'title_eyebrow': eyebrow,
            'description': ribbon,
            'scope_label': scope_label or '',
            'edition_label': Player._CARD_EDITIONS.get(paint.get('key') or '', 'Auction Edition'),
            'ink': paint.get('ink') or '#1e5bb8',
            'bright': paint.get('bright') or '#f5a623',
            'night_color': night_color,
            'key': paint.get('key') or 'vanilla',
            'cards': cards,
        })

    def _top_bid_poster_jpg(self, lines, scope_label, scope_style, night_color=None):
        """One 1080×1350 sheet for these sales.

        Prefers the premium Pillow compositor (reference look). Falls back to
        the legacy wkhtml template if Pillow fails.
        night_color paints the sheet from a tier colour. Empty keeps the theme.
        """
        import shutil

        self.ensure_one()
        if not lines:
            return None

        try:
            jpg = self._top_bid_poster_pil_jpg(lines, scope_label, night_color)
            if jpg:
                return jpg
        except Exception:
            _logger.exception(
                'Premium Top 5 Bid poster failed; trying HTML fallback')

        Player = self.env['auction.team.player']
        binary = Player._card_render_binary()
        if not binary:
            raise UserError(_(
                'Could not render the top bid poster (Pillow failed and '
                'wkhtmltoimage was not found on the server).'
            ))

        paint = self._top_bid_palette()
        medal_for = {1: 'gold', 2: 'silver', 3: 'bronze'}
        badge_ink = night_color or paint['ink']
        plain_badge = 'background:%s;color:#ffffff;border:2px solid #e8c25a;' % (
            self._top_bid_mix(badge_ink, '#000000', 0.45 if night_color else 0.18))
        cards = []
        for index, line in enumerate(lines, start=1):
            player = line.player_id
            team = line.auction_id.team_id or player.assigned_team_id
            metal = medal_for.get(index)
            photo = player.photo
            player_name = (player.name or 'Player').upper()
            team_name = ((team.name if team else '') or 'Team').upper()
            points_display = self.format_points(line.points or 0)
            is_hero = index == 1
            if is_hero:
                photo_box = (880, 1016)
            else:
                photo_box = (200, 200)
            cards.append({
                'rank': index,
                'is_hero': is_hero,
                'row_style': 'top:%dpx;' % (736 + (index - 2) * 118),
                'medal_uri': self._top_bid_medal_uri(metal, index) if metal else '',
                'badge_style': '' if metal else plain_badge,
                'player_name': player_name,
                'name_style': 'font-size:%dpx;' % (
                    self._top_bid_name_size(player_name) + (20 if is_hero else 0)
                ),
                'initials': self._top_bid_initials(player.name),
                'role': self._top_bid_role(player),
                'photo_uri': self._top_bid_face_crop(photo, photo_box[0], photo_box[1]),
                'team_name': team_name,
                'team_style': 'font-size:%dpx;' % self._top_bid_team_size(
                    team_name,
                    360 if is_hero else 210,
                    28 if is_hero else 18,
                ),
                'team_logo_uri': self._top_bid_logo_box(team.logo, 280 if is_hero else 64) if team else '',
                'team_initials': self._top_bid_initials(team.name if team else 'Team'),
                'points_display': points_display,
                'amount_style': 'font-size:%dpx;' % max(
                    22, self._top_bid_points_size(points_display) + (6 if is_hero else -6)
                ),
            })

        tournament_name = self.name or 'Tournament'
        description = (self.description or '').strip()
        workdir = Player._card_workdir()
        jpg = None
        try:
            html = self.env['ir.qweb']._render('auction_module.top_bid_poster', {
                'font_css': self._top_bid_font_css(),
                'theme_css': self._top_bid_theme_css(paint, night_color),
                'stadium_uri': self._top_bid_stadium_uri(),
                'brand_logo_svg': self._top_bid_brand_svg('#FFFFFF'),
                'tournament_name': tournament_name,
                'title_style': 'font-size:%dpx;' % self._top_bid_team_size(
                    tournament_name, 560, 36, 22),
                'gavel_uri': self._top_bid_gavel_uri(),
                'description': description,
                'desc_style': 'font-size:%dpx;' % min(15, self._top_bid_desc_size(description)),
                'tournament_logo_uri': self._top_bid_logo_box(self.logo, 400),
                'tournament_initials': self._top_bid_initials(tournament_name),
                'edition_label': Player._CARD_EDITIONS.get(paint.get('key') or '', 'Auction Edition'),
                'scope_label': scope_label,
                'scope_style': scope_style,
                'cards': cards,
            })
            if isinstance(html, bytes):
                html = html.decode('utf-8')
            jpg = self._top_bid_html_to_jpg(str(html), workdir, binary)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if not jpg:
            raise UserError(_('Could not render the top bid poster.'))
        return jpg

    def _rules_poster_auction(self):
        """The shared rule sheet. Every team is given the same rules."""
        self.ensure_one()
        return self.env['auction.auction'].sudo().search([
            ('tournament_id', '=', self.id),
            ('active', '=', True),
        ], order='id', limit=1)

    @staticmethod
    def _rules_poster_num(amount):
        try:
            num = int(amount or 0)
        except (TypeError, ValueError):
            num = 0
        return '{:,}'.format(num)

    @staticmethod
    def _rules_poster_ink(color):
        """Dark ink on a light tier colour, white ink on a dark one."""
        hex_color = (color or '').lstrip('#')
        if len(hex_color) == 3:
            hex_color = ''.join(ch * 2 for ch in hex_color)
        try:
            red = int(hex_color[0:2], 16)
            green = int(hex_color[2:4], 16)
            blue = int(hex_color[4:6], 16)
        except (TypeError, ValueError):
            return '#ffffff'
        luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255
        return '#12243f' if luminance > 0.62 else '#ffffff'

    def _rules_poster_theme(self, theme=None):
        """Colours for the rules poster, matching the showcase theme pair."""
        theme = (theme or self.player_display_template or 'standard').strip().lower()
        # bg is the paper/navy, accent is the theme gold. Light themes use dark ink.
        themes = {
            'butterscotch': {
                'bg_top': '#3A2E14', 'bg_mid': '#16120C', 'bg_bot': '#070B14',
                'title': '#FFFFFF', 'title_shadow': '#070B14', 'season': '#F5C842',
                'pill': '#C8960C', 'pill_text': '#070B14',
                'header_from': '#C8960C', 'header_to': '#F5C842', 'header_text': '#070B14',
                'stat_from': '#FFF8DC', 'stat_to': '#F5C842', 'stat_text': '#070B14',
                'bullet': '#C8960C', 'ink': '#1A1408',
            },
            'cherry': {
                'bg_top': '#4A1020', 'bg_mid': '#1A060C', 'bg_bot': '#070104',
                'title': '#FFFFFF', 'title_shadow': '#070104', 'season': '#FB7185',
                'pill': '#9F1239', 'pill_text': '#FFFFFF',
                'header_from': '#9F1239', 'header_to': '#E11D48', 'header_text': '#FFFFFF',
                'stat_from': '#FFE4E8', 'stat_to': '#FB7185', 'stat_text': '#1A0408',
                'bullet': '#E11D48', 'ink': '#1A0408',
            },
            'vanilla': {
                'bg_top': '#2A3A56', 'bg_mid': '#142036', 'bg_bot': '#0D1524',
                'title': '#FFFFFF', 'title_shadow': '#0D1524', 'season': '#C4B8A0',
                'pill': '#8A7D62', 'pill_text': '#121820',
                'header_from': '#8A7D62', 'header_to': '#C4B8A0', 'header_text': '#121820',
                'stat_from': '#F4EFE4', 'stat_to': '#C4B8A0', 'stat_text': '#121820',
                'bullet': '#8AA6D4', 'ink': '#121820',
            },
            'pistah': {
                'bg_top': '#1A4022', 'bg_mid': '#0B1A0E', 'bg_bot': '#060E08',
                'title': '#FFFFFF', 'title_shadow': '#060E08', 'season': '#A8E063',
                'pill': '#2E7D32', 'pill_text': '#F4FFF0',
                'header_from': '#2E7D32', 'header_to': '#6BBF4E', 'header_text': '#061208',
                'stat_from': '#E8F5E9', 'stat_to': '#A8E063', 'stat_text': '#061208',
                'bullet': '#2E7D32', 'ink': '#061208',
            },
            'blueberry': {
                'bg_top': '#16356E', 'bg_mid': '#0A1220', 'bg_bot': '#050A14',
                'title': '#FFFFFF', 'title_shadow': '#050A14', 'season': '#93C5FD',
                'pill': '#1E3A8A', 'pill_text': '#FFFFFF',
                'header_from': '#1E3A8A', 'header_to': '#3B82F6', 'header_text': '#FFFFFF',
                'stat_from': '#DBEAFE', 'stat_to': '#93C5FD', 'stat_text': '#050A14',
                'bullet': '#3B82F6', 'ink': '#050A14',
            },
            'blackberry': {
                'bg_top': '#3A2460', 'bg_mid': '#1A1424', 'bg_bot': '#101113',
                'title': '#FFFFFF', 'title_shadow': '#101113', 'season': '#A77BFF',
                'pill': '#4C1D95', 'pill_text': '#FFFFFF',
                'header_from': '#4C1D95', 'header_to': '#7629D9', 'header_text': '#FFFFFF',
                'stat_from': '#EDE9FE', 'stat_to': '#C4B5FD', 'stat_text': '#101113',
                'bullet': '#7629D9', 'ink': '#101113',
            },
            'lemon': {
                'bg_top': '#FFF8E4', 'bg_mid': '#FBF3D8', 'bg_bot': '#F4ECD0',
                'title': '#1A1608', 'title_shadow': '#E6D7A2', 'season': '#8F7400',
                'pill': '#C9A400', 'pill_text': '#1A1608',
                'header_from': '#8F7400', 'header_to': '#C9A400', 'header_text': '#1A1608',
                'stat_from': '#FFF8DC', 'stat_to': '#E6C200', 'stat_text': '#1A1608',
                'bullet': '#8F7400', 'ink': '#1A1608',
            },
            'strawberry': {
                'bg_top': '#FFF5F8', 'bg_mid': '#FFE4EE', 'bg_bot': '#F8D0E0',
                'title': '#1A0A12', 'title_shadow': '#F8BBD0', 'season': '#C2185B',
                'pill': '#880E4F', 'pill_text': '#FFFFFF',
                'header_from': '#880E4F', 'header_to': '#C2185B', 'header_text': '#FFFFFF',
                'stat_from': '#FCE4EC', 'stat_to': '#F48FB1', 'stat_text': '#1A0A12',
                'bullet': '#C2185B', 'ink': '#1A0A12',
            },
            'standard': {
                'bg_top': '#F7FAFE', 'bg_mid': '#E8F1FB', 'bg_bot': '#D6E6F8',
                'title': '#1A202C', 'title_shadow': '#D6E6F8', 'season': '#1058B0',
                'pill': '#F5A623', 'pill_text': '#1A202C',
                'header_from': '#0D47A1', 'header_to': '#1058B0', 'header_text': '#FFFFFF',
                'stat_from': '#FFE8A3', 'stat_to': '#F5A623', 'stat_text': '#1A202C',
                'bullet': '#F5A623', 'ink': '#1A202C',
            },
        }
        return dict(themes.get(theme) or themes['standard'])

    def _rules_poster_mallet_uri(self):
        """Wooden gavel picture for the rules poster."""
        import os
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'static', 'src', 'img', 'wooden_mallet.png',
        )
        with open(path, 'rb') as fh:
            raw = base64.b64encode(fh.read()).decode('ascii')
        return 'data:image/png;base64,' + raw

    def _rules_poster_theme_css(self, theme=None):
        c = self._rules_poster_theme(theme)
        return (
            "html, body {{ background: {bg_bot}; }}"
            ".sheet {{ color: {ink}; background-color: {bg_mid};"
            " background-image: -webkit-linear-gradient(top, {bg_top} 0%, {bg_mid} 46%, {bg_bot} 100%); }}"
            ".name {{ color: {title}; text-shadow: 0 3px 0 {title_shadow}; }}"
            ".season {{ color: {season}; }}"
            ".rules {{ background-color: {pill}; color: {pill_text}; }}"
            ".hd {{ color: {header_text};"
            " background-image: -webkit-linear-gradient(left, {header_from} 0%, {header_to} 100%); }}"
            ".stat-v {{ color: {stat_text};"
            " background-image: -webkit-linear-gradient(top, {stat_from} 0%, {stat_to} 100%); }}"
            ".bullet {{ background: {bullet}; }}"
            ".foot-name {{ color: {ink}; }}"
            ".logo-ph {{ color: {header_text};"
            " background-image: -webkit-linear-gradient(135deg, {header_to} 0%, {header_from} 100%); }}"
        ).format(**c)

    def action_download_auction_rules(self):
        """Download the auction rules poster at the Top 5 bids size, 1080×1350."""
        import shutil
        from datetime import datetime

        self.ensure_one()
        auction = self._rules_poster_auction()
        if not auction:
            raise UserError(_(
                'Set auction rules for this tournament before downloading the rules poster.'
            ))

        Player = self.env['auction.team.player']
        binary = Player._card_render_binary()
        if not binary:
            raise UserError(_(
                'The wkhtmltoimage tool was not found on the server, which is '
                'required to render the poster.'
            ))

        unit = self.get_point_unit()
        unit_name = ((unit.name if unit else '') or 'Points').strip() or 'Points'
        unit_label = unit_name.upper()
        global_base = auction.base_point or 0
        purse = auction.total_point or 0
        squad = auction.max_players or 0
        base_display = self.format_points(global_base) if global_base else '—'
        purse_display = self._rules_poster_num(purse)

        tiers = []
        capped_tiers = []
        for line in auction.tier_limit_ids.sorted(
            key=lambda tl: ((tl.tier_id.sequence or 0), tl.tier_id.id or 0)
        ):
            tier = line.tier_id
            color = (tier.color or '#3498db') if tier else '#3498db'
            if not re.match(r'^#[0-9A-Fa-f]{3,8}$', color or ''):
                color = '#3498db'
            raw_name = (tier.name if tier else 'Tier').strip() or 'Tier'
            label = raw_name.upper()
            if 'TIER' not in label:
                label = '%s TIER' % label
            base = line.base_point if line.base_point and line.base_point > 0 else global_base
            cap = line.max_call or 0
            min_p = int(line.min_players or 0)
            max_p = int(line.max_players or 0)
            tiers.append({
                'name': label,
                'color': color,
                'min_players': self._rules_poster_num(min_p) if min_p > 0 else '—',
                'max_players': (
                    '∞' if max_p <= 0 else self._rules_poster_num(max_p)
                ),
                'range': self.env['auction.auction']._format_tier_range_label(min_p, max_p),
                'base': self.format_points(base) if base else '—',
                'max_call': self.format_points(cap) if cap > 0 else '—',
            })
            if cap > 0:
                capped_tiers.append({
                    'name': label,
                    'color': color,
                    'ink': self._rules_poster_ink(color),
                    'max_call': self.format_points(cap),
                })

        slabs = []
        for slab in auction.auction_bid_slab_ids.sorted('from_amount'):
            step = slab.increment or 0
            step_label = '+%s' % self._rules_poster_num(step) if step else '—'
            slabs.append({
                'from': self._rules_poster_num(slab.from_amount),
                'to': self._rules_poster_num(slab.to_amount),
                'step': step_label,
            })

        points_word = unit_name.lower()
        key_points = [
            {'text': 'Each team has a total budget of %s %s.' % (purse_display, points_word)},
            {'text': 'Each team can build a squad of %s players.' % self._rules_poster_num(squad)},
            {'text': 'Base value for each player is %s.' % base_display},
            {'text': 'Bidding will follow the defined bid slab and tier limits.'},
        ]
        if auction.max_limited == 'yes' and (auction.max_points or 0) > 0:
            key_points.append({
                'text': 'A single player cannot be sold above %s.' % self.format_points(auction.max_points),
            })
        key_points.extend(capped_tiers)

        panel_top = 492
        footer_limit = 1258
        gap = 14
        tier_h = 96 + max(len(tiers), 1) * 42
        slab_h = 96 + max(len(slabs), 1) * 42
        keys_h = 64 + len(key_points) * 36
        slab_top = panel_top + tier_h + gap
        keys_top = slab_top + slab_h + gap
        overflow = (keys_top + keys_h) - footer_limit
        if overflow > 0:
            tier_cut = min(overflow, max(0, tier_h - 150))
            tier_h -= tier_cut
            overflow -= tier_cut
            slab_top = panel_top + tier_h + gap
            keys_top = slab_top + slab_h + gap
            if overflow > 0:
                keys_h = max(110, keys_h - overflow)

        tournament_name = (self.name or 'Tournament').upper()
        n = len(tournament_name)
        if n <= 14:
            title_px = 46
        elif n <= 22:
            title_px = 38
        elif n <= 32:
            title_px = 30
        else:
            title_px = 24

        workdir = Player._card_workdir()
        jpg = None
        try:
            html = self.env['ir.qweb']._render('auction_module.auction_rules_poster', {
                'font_css': self._top_bid_font_css(),
                'brand_logo_svg': self._top_bid_brand_svg().replace(
                    'fill="white"', 'fill="#10224f"'),
                'tournament_name': tournament_name,
                'title_style': 'font-size:%dpx;' % title_px,
                'description': (self.description or '').strip(),
                'tournament_logo_uri': self._top_bid_logo_box(self.logo, 280),
                'tournament_initials': self._top_bid_initials(self.name),
                'unit_label': unit_label,
                'purse_display': purse_display,
                'squad_display': self._rules_poster_num(squad),
                'base_display': base_display,
                'tiers': tiers,
                'show_max_call': bool(capped_tiers),
                'slabs': slabs,
                'key_points': key_points,
                'tier_style': 'height:%dpx;' % tier_h,
                'slab_style': 'top:%dpx;height:%dpx;' % (slab_top, slab_h),
                'keys_style': 'top:%dpx;height:%dpx;' % (keys_top, keys_h),
                'gavel_style': 'top:%dpx;' % (slab_top + 12),
                'theme_css': self._rules_poster_theme_css(),
                'mallet_uri': self._rules_poster_mallet_uri(),
            })
            if isinstance(html, bytes):
                html = html.decode('utf-8')
            jpg = self._top_bid_html_to_jpg(str(html), workdir, binary, 1080, 1350)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if not jpg:
            raise UserError(_('Could not render the auction rules poster.'))

        tname = re.sub(r'[^A-Za-z0-9]+', '_', self.name or 'Tournament').strip('_') or 'Tournament'
        filename = 'Auction_Rules_%s_%s.jpg' % (
            tname, datetime.now().strftime('%Y%m%d_%H%M%S'))
        attachment = self.env['ir.attachment'].sudo().create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(jpg),
            'mimetype': 'image/jpeg',
            'res_model': 'auction.tournament',
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }

    def action_view_jersey_players(self):
        """Open the jersey view for sold/in-auction players in this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Jersey View — %s' % self.name,
            'res_model': 'auction.team.player',
            'view_mode': 'kanban,tree,form',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_jersy_kanban').id, 'kanban'),
                (self.env.ref('auction_module.view_auction_team_player_jersy_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_form').id, 'form'),
            ],
            'domain': [('tournament_id', '=', self.id), ('state', 'not in', ['draft', 'unsold'])],
            'context': {'default_tournament_id': self.id},
        }

    def action_toggle_live_board(self):
        """Toggle the live board active/stopped state."""
        for rec in self:
            rec.live_board_active = not rec.live_board_active

    def action_toggle_live_board_code_protected(self):
        """Toggle whether the public live board requires the Tournament Code."""
        for rec in self:
            # Write via sudo so SaaS / non-admin organisers persist the change
            # even when the form save path is restricted.
            rec.sudo().write({
                'live_board_code_protected': not bool(rec.live_board_code_protected),
            })
        return True

    def _sync_owner_bid_timer_with_break(self, break_active):
        """Hold the on-stage bid clock while Break Time is on; resume when it ends."""
        Player = self.env['auction.team.player'].sudo()
        for rec in self:
            on_stage = Player.search([
                ('tournament_id', '=', rec.id),
                ('is_on_stage', '=', True),
                ('state', '=', 'auction'),
            ], limit=1)
            if not on_stage:
                continue
            try:
                if break_active:
                    if hasattr(on_stage, 'action_hold_owner_bid_timer'):
                        on_stage.action_hold_owner_bid_timer()
                else:
                    if hasattr(on_stage, 'action_resume_owner_bid_timer'):
                        on_stage.action_resume_owner_bid_timer()
            except Exception:
                _logger.exception(
                    'break-time bid timer sync failed tournament=%s player=%s active=%s',
                    rec.id, on_stage.id, break_active,
                )

    def _break_ends_at_ms(self):
        """Epoch milliseconds when the break countdown reaches zero.

        0 means there is no countdown to show (not on a break, or no duration).
        """
        self.ensure_one()
        minutes = self.break_duration_minutes
        if not self.break_time_active or not self.break_started_at or minutes <= 0:
            return 0
        ends = self.break_started_at + timedelta(minutes=minutes)
        return calendar.timegm(ends.utctimetuple()) * 1000

    def _break_minutes(self, duration_minutes):
        """Minutes for one pause. Missing or invalid values fall back to 2."""
        if duration_minutes in (None, False, ''):
            return None
        try:
            minutes = int(duration_minutes)
        except (TypeError, ValueError):
            return 2
        return max(1, min(minutes, 120))

    def action_toggle_break_time(self, duration_minutes=None):
        """Toggle break time on the live board and hold/resume the bid timer.

        ``duration_minutes`` is the countdown chosen in the Pause modal.
        """
        minutes = self._break_minutes(duration_minutes)
        for rec in self:
            turning_on = not rec.break_time_active
            vals = {'break_time_active': turning_on}
            if turning_on and minutes and not rec.break_time_active:
                vals['break_duration_minutes'] = minutes
            rec.write(vals)
            rec._sync_owner_bid_timer_with_break(turning_on)
        return True

    def action_set_break_time(self, active=True, duration_minutes=None):
        """Explicitly enable/disable break time (projector + live board + bid timer).

        ``duration_minutes`` sets the live countdown when the break starts.
        """
        active = bool(active)
        minutes = self._break_minutes(duration_minutes)
        for rec in self:
            vals = {'break_time_active': active}
            if active and minutes and not rec.break_time_active:
                vals['break_duration_minutes'] = minutes
            rec.write(vals)
            rec._sync_owner_bid_timer_with_break(active)
        return active

    def action_clear_stage(self):
        """Clear the is_on_stage flag from all players in this tournament."""
        for rec in self:
            self.env['auction.team.player'].sudo().search([
                ('tournament_id', '=', rec.id),
                ('is_on_stage', '=', True),
            ]).write({'is_on_stage': False})

    def action_clear_auction_history(self):
        """Permanently delete auction.history rows for this tournament only."""
        History = self.env['auction.history'].sudo().with_context(active_test=False)
        for rec in self:
            history = History.search([('tournament_id', '=', rec.id)])
            count = len(history)
            if history:
                history.unlink()
            if self.env.context.get('revoke_wizard'):
                continue
            message = _(
                'Cleared %(count)s auction history record(s) for "%(name)s".'
            ) % {'count': count, 'name': rec.name}
            if hasattr(self.env.user, 'notify_success'):
                self.env.user.notify_success(message)
        return True

    def action_open_revoke_transactions(self):
        """Open the combined restore wizard for stage, history, sold and unsold."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Restore Transactions'),
            'res_model': 'auction.revoke.transactions.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }

    def _assert_can_deactivate_tournament(self):
        """Hook for SaaS / extra access checks before archive."""
        return True

    def action_deactivate_tournament(self):
        """Open the consent wizard before archiving this tournament."""
        self.ensure_one()
        self._assert_can_deactivate_tournament()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Deactivate Tournament'),
            'res_model': 'auction.deactivate.tournament.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }

    def action_open_rename_wizard(self):
        """Open the name-change wizard that previews public URL impact."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Update Tournament Name'),
            'res_model': 'auction.tournament.rename.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
                'default_new_name': self.name or '',
            },
        }

    def _archive_tournament_data(self):
        """Archive the tournament and all its related records.

        Archives in order:
          1. Hard-delete deleted-player recycle bin (auction.team.player.deleted)
          2. Players   (auction.team.player)
          3. Auctions  (auction.auction)
          4. History   (auction.history)
          5. Teams     (auction.team)
          6. Advertisers/Sponsors (auction.advertiser)
          7. The tournament itself

        Uses sudo() throughout so the operation succeeds regardless of
        which user triggers it (organizer vs admin).
        """
        self._assert_can_deactivate_tournament()
        for rec in self:
            # 1. Recycle bin is no longer needed after deactivation — hard delete
            deleted_players = self.env['auction.team.player.deleted'].sudo().search([
                ('tournament_id', '=', rec.id),
            ])
            if deleted_players:
                deleted_players.unlink()

            # 2. Players
            self.env['auction.team.player'].sudo().with_context(active_test=False).search([
                ('tournament_id', '=', rec.id),
            ]).write({'active': False})

            # 3. Auction (team auction records — also covers bid slabs / tier limits
            #    through their parent being inactive)
            self.env['auction.auction'].sudo().with_context(active_test=False).search([
                ('tournament_id', '=', rec.id),
            ]).write({'active': False})

            # 4. Auction history
            self.env['auction.history'].sudo().with_context(active_test=False).search([
                ('tournament_id', '=', rec.id),
            ]).write({'active': False})

            # 5. Teams
            self.env['auction.team'].sudo().with_context(active_test=False).search([
                ('tournament_id', '=', rec.id),
            ]).write({'active': False})

            # 6. Advertisers / sponsors
            self.env['auction.advertiser'].sudo().with_context(active_test=False).search([
                ('tournament_id', '=', rec.id),
            ]).write({'active': False})

            # 7. Archive the tournament itself
            rec.sudo().write({'active': False})

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'auction.tournament',
            'view_mode': 'kanban,list,form',
            'target': 'current',
        }

    def _assert_can_reactivate_tournament(self):
        """Only AuctionChamp administrators may restore an archived tournament."""
        if self.env.su:
            return True
        if not self.env.user.has_group('auction_module.group_auction_group_admin'):
            raise AccessError(_(
                'Only administrators can re-activate an archived tournament.'
            ))
        return True

    def action_reactivate_tournament(self):
        """Open the consent wizard before restoring this archived tournament."""
        self.ensure_one()
        self._assert_can_reactivate_tournament()
        if self.active:
            raise UserError(_('This tournament is already active.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Re-Activate Tournament'),
            'res_model': 'auction.reactivate.tournament.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }

    def _unarchive_tournament_data(self):
        """Restore an archived tournament and its related records.

        Reverse of ``_archive_tournament_data``. Recycle-bin players that were
        hard-deleted on deactivate cannot be restored.
        """
        self._assert_can_reactivate_tournament()
        ctx = {'active_test': False}
        for rec in self:
            if rec.active:
                continue
            domain = [('tournament_id', '=', rec.id)]
            rec.sudo().write({'active': True})
            self.env['auction.advertiser'].sudo().with_context(**ctx).search(domain).write(
                {'active': True}
            )
            self.env['auction.team'].sudo().with_context(**ctx).search(domain).write(
                {'active': True}
            )
            self.env['auction.history'].sudo().with_context(**ctx).search(domain).write(
                {'active': True}
            )
            self.env['auction.auction'].sudo().with_context(**ctx).search(domain).write(
                {'active': True}
            )
            self.env['auction.team.player'].sudo().with_context(**ctx).search(domain).write(
                {'active': True}
            )
        tournament = self[:1]
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'auction.tournament',
            'res_id': tournament.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_open_registration_link(self):
        """Open the public player registration form in a new browser tab."""
        db_name = self.env.cr.dbname
        url = '/{}/{}/player/register'.format(db_name, self.slug) if self.slug else '/{}/player/register'.format(db_name)
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_admin_registration_link(self):
        """Open the organiser admin registration form (tournament-code unlock)."""
        self.ensure_one()
        if not self.slug:
            raise UserError(_('Tournament slug is required before opening admin registration.'))
        url = '/{}/{}/player/register/admin'.format(self.env.cr.dbname, self.slug)
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_projector_link(self):
        """Open the public projector screen in a new browser tab."""
        self.ensure_one()
        url = self.projector_url
        if not url:
            raise UserError(_(
                'Projector URL is not available. Set auction rules and ensure '
                'the tournament has a slug first.'
            ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def youtube_embed_id(self):
        """11-character YouTube video / live ID, or empty."""
        self.ensure_one()
        raw = (self.youtube_url or '').strip()
        if not raw:
            return ''
        match = _YOUTUBE_ID_RE.search(raw)
        return match.group(1) if match else ''

    def action_open_youtube_overlay(self):
        """Open the transparent OBS overlay in a new tab."""
        self.ensure_one()
        url = self.youtube_overlay_url
        if not url:
            raise UserError(_(
                'YouTube Overlay URL is not available. Set auction rules and '
                'ensure the tournament has a slug first.'
            ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_youtube_watch(self):
        """Open the public Watch page in a new tab."""
        self.ensure_one()
        url = self.youtube_watch_url
        if not url:
            raise UserError(_(
                'Watch URL is not available. Set auction rules and ensure '
                'the tournament has a slug first.'
            ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_live_board(self):
        """Open the public Live Board URL in a new tab (share link for outsiders)."""
        self.ensure_one()
        url = self.live_board_url
        if not url:
            if self.slug:
                url = '/%s/%s/auction/live-board' % (self.env.cr.dbname, self.slug)
            else:
                raise UserError(_(
                    'Live Board URL is not available until the tournament has a name/slug.'
                ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_payment_tracker(self):
        """Open Payment Tracker as a backend client action (no URL redirect)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'auction_module.payment_marker',
            'name': 'Payment Tracker',
            'target': 'current',
            'context': {'tournament_id': self.id},
            'params': {'tournament_id': self.id},
        }

    def action_open_bid_summary(self):
        """Open the public Bid Summary (team balance) page in a new tab."""
        self.ensure_one()
        url = self.bid_summary_url
        if not url:
            if self.slug:
                url = '/%s/%s/auction/show/team/balance' % (self.env.cr.dbname, self.slug)
            else:
                raise UserError(_(
                    'Bid Summary URL is not available until the tournament has a name/slug.'
                ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_squad_display(self):
        """Open the public full-screen Squad View in a new tab."""
        self.ensure_one()
        url = self.squad_view_url
        if not url:
            if self.slug:
                url = '/%s/%s/auction/squad' % (self.env.cr.dbname, self.slug)
            else:
                raise UserError(_(
                    'Squad View is not available until the tournament has a name/slug.'
                ))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_open_pool_generator(self):
        """Open Pool & Fixture Generator scoped to this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'auction_module.pool_generator',
            'name': 'Pool & Fixture Generator — %s' % (self.name or 'Tournament'),
            'target': 'current',
            'context': {
                'tournament_id': self.id,
                'active_id': self.id,
                'active_model': 'auction.tournament',
            },
            'params': {'tournament_id': self.id},
        }

    def action_share_whatsapp(self):
        """Open the WhatsApp Share wizard for this tournament.

        Builds a ready-to-send message containing the tournament name, date,
        venue, player registration URL, and WhatsApp group link (if set).
        The wizard lets the organiser preview the poster, copy the message, or
        open WhatsApp directly with the text pre-filled.
        """
        self.ensure_one()
        import urllib.parse

        # ── Compose message ──────────────────────────────────────────────────
        lines = ['🏆 *{}*'.format(self.name)]

        if self.description:
            lines.append(self.description)

        date_label = self.format_tournament_dates(fmt='%d %B %Y')
        if date_label:
            lines.append('📅 *Date:* {}'.format(date_label))

        venue_text = self.get_venue_label()
        if venue_text:
            lines.append('📍 *Venue:*\n{}'.format(venue_text))

        if self.registration_url:
            lines.append('\n📝 *Register here:*\n{}'.format(self.registration_url))

        if self.whatsapp_group_link:
            lines.append('💬 *Join our WhatsApp Group:*\n{}'.format(self.whatsapp_group_link))

        message = '\n'.join(lines)
        whatsapp_url = 'https://api.whatsapp.com/send?text={}'.format(
            urllib.parse.quote(message, safe='')
        )

        wizard = self.env['auction.whatsapp.share.wizard'].create({
            'tournament_id': self.id,
            'message': message,
            'whatsapp_url': whatsapp_url,
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'auction.whatsapp.share.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_remove_duplicates(self):
        """Open the Remove Duplicate Players wizard for this tournament."""
        return {
            'type': 'ir.actions.act_window',
            'name': 'Remove Duplicate Players',
            'res_model': 'auction.remove.duplicates.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def action_upload_teams(self):
        """Open the Excel + logo ZIP team uploader for this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Upload Teams & Tiers',
            'res_model': 'auction.team.upload.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def action_print_player_cards(self):
        """Open the player-card print wizard for this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Print Player Cards'),
            'res_model': 'auction.player.card.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def action_export_sold_unsold(self):
        """Open Excel export wizard for Registered / Sold / Unsold / Jersey."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Export Players',
            'res_model': 'auction.player.stage.export.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def action_upload_players(self):
        """Open the Excel + photo ZIP player uploader for this tournament."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Upload Players',
            'res_model': 'auction.player.upload.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    def action_open_player_categorization(self):
        """Open the Player Categorization board for this tournament."""
        self.ensure_one()
        if not isinstance(self.id, int):
            raise UserError(_('Save the tournament first, then open Player Categorization.'))
        return {
            'type': 'ir.actions.client',
            'tag': 'auction_module.player_categorization',
            'name': 'Player Categorization — %s' % (self.name or 'Tournament'),
            'target': 'current',
            'context': {
                'tournament_id': self.id,
                'active_id': self.id,
                'active_model': 'auction.tournament',
            },
            'params': {'tournament_id': self.id},
        }

    # ── Player Categorization board (client action RPC) ───────────────────

    @api.model
    def _categorization_tournament(self, tournament_id):
        tournament = self.browse(tournament_id)
        if not tournament.exists():
            raise UserError(_('Tournament not found.'))
        return tournament

    @api.model
    def _categorization_player_payload(self, player, sport):
        team = player.assigned_team_id
        role_label = ''
        if sport == 'football':
            role_label = (
                player.dominant_position_id.name
                if player.dominant_position_id else ''
            )
        else:
            role_label = player.role or ''
        return {
            'id': player.id,
            'sl_no': player.sl_no or 0,
            'name': player.name or '',
            'photo_url': '/web/image/auction.team.player/%d/photo' % player.id,
            'tier_id': player.tier_id.id if player.tier_id else False,
            'icon_player': bool(player.icon_player),
            'state': player.state or '',
            'role_label': role_label,
            'team_id': team.id if team else False,
            'team_name': team.name if team else '',
            'team_logo_url': (
                '/web/image/auction.team/%d/logo' % team.id if team else ''
            ),
        }

    @api.model
    def categorization_bootstrap(self, tournament_id):
        """Return tiers, players, and teams for the categorization board."""
        tournament = self._categorization_tournament(tournament_id)
        sport = tournament.tournament_type or 'cricket'
        Tier = self.env['auction.player.tier'].sudo()
        Player = self.env['auction.team.player'].sudo()
        Team = self.env['auction.team'].sudo()

        tiers = Tier.search([('tournament_id', '=', tournament.id)], order='sequence asc, id asc')
        players = Player.search(
            [('tournament_id', '=', tournament.id)],
            order='sl_no asc, id asc',
        )
        teams = Team.search(
            [('tournament_id', '=', tournament.id)],
            order='name asc',
        )

        tier_payload = []
        for tier in tiers:
            tier_players = players.filtered(lambda p, t=tier: p.tier_id.id == t.id)
            tier_payload.append({
                'id': tier.id,
                'name': tier.name or '',
                'color': tier.color or '#3498db',
                'sequence': tier.sequence or 0,
                'is_an_icon_tier': bool(tier.is_an_icon_tier),
                'mystery': bool(tier.mystery),
                'player_ids': tier_players.ids,
                'count': len(tier_players),
            })

        unassigned = players.filtered(lambda p: not p.tier_id)
        has_icon = any(t['is_an_icon_tier'] for t in tier_payload)

        return {
            'tournament': {
                'id': tournament.id,
                'name': tournament.name or '',
                'tournament_type': sport,
                'has_icon_tier': has_icon,
            },
            'tiers': tier_payload,
            'unassigned': {
                'player_ids': unassigned.ids,
                'count': len(unassigned),
            },
            'players': {
                str(p.id): self._categorization_player_payload(p, sport)
                for p in players
            },
            'teams': [{
                'id': team.id,
                'name': team.name or '',
                'logo_url': '/web/image/auction.team/%d/logo' % team.id,
            } for team in teams],
            'tier_colors': [
                c[0] for c in self.env['auction.player.tier']._fields['color'].selection
            ],
        }

    @api.model
    def _categorization_clear_icon(self, player):
        """Remove icon status without restoring previous_tier (caller sets tier)."""
        if not player.icon_player:
            return
        team = player.assigned_team_id
        player.write({
            'assigned_team_id': False,
            'state': 'auction',
            'icon_player': False,
            'previous_tier_id': False,
        })
        if team:
            team.key_player_ids = [(3, player.id)]

    @api.model
    def _categorization_set_icon(self, player, team, icon_tier):
        if not team:
            raise UserError(_('Please select a team for the Icon Player.'))
        if player.tournament_id and team.tournament_id != player.tournament_id:
            raise UserError(_(
                'Selected team "%s" does not belong to this tournament.'
            ) % team.name)
        old_team = player.assigned_team_id
        if player.icon_player and old_team and old_team != team:
            old_team.key_player_ids = [(3, player.id)]
        prev_tier = False
        if not player.icon_player and player.tier_id and not player.tier_id.is_an_icon_tier:
            prev_tier = player.tier_id.id
        elif player.previous_tier_id:
            prev_tier = player.previous_tier_id.id
        player.write({
            'icon_player': True,
            'state': 'sold',
            'assigned_team_id': team.id,
            'previous_tier_id': prev_tier,
            'tier_id': icon_tier.id,
        })
        team.key_player_ids = [(4, player.id)]

    @api.model
    def _categorization_resequence(self, tournament, ordered_player_ids):
        """Assign sl_no 1..n from the board order (two-pass)."""
        Player = self.env['auction.team.player'].sudo()
        players = Player.browse([i for i in ordered_player_ids if i]).exists()
        by_id = {p.id: p for p in players}
        ordered = [by_id[i] for i in ordered_player_ids if i in by_id]
        # Include any players missing from the board payload (safety)
        remaining = Player.search([
            ('tournament_id', '=', tournament.id),
            ('id', 'not in', [p.id for p in ordered]),
        ], order='sl_no asc, id asc')
        ordered = list(ordered) + list(remaining)
        offset = 100000
        for i, player in enumerate(ordered, start=1):
            player.sl_no = offset + i
        for i, player in enumerate(ordered, start=1):
            player.sl_no = i
        return len(ordered)

    @api.model
    def categorization_move_player(
        self, tournament_id, player_id, target_tier_id,
        index=None, team_id=None, column_orders=None,
    ):
        """Move one player — thin wrapper around multi-move."""
        return self.categorization_move_players(
            tournament_id,
            [player_id] if player_id else [],
            target_tier_id,
            index=index,
            team_id=team_id,
            column_orders=column_orders,
        )

    @api.model
    def categorization_move_players(
        self, tournament_id, player_ids, target_tier_id,
        index=None, team_id=None, column_orders=None,
    ):
        """Move one or more players to a tier (icon requires team_id) and resequence.

        ``column_orders``: optional list of ``{tier_id, player_ids}`` reflecting
        the full board after the drop (preferred for accurate order).
        """
        tournament = self._categorization_tournament(tournament_id)
        Player = self.env['auction.team.player'].sudo()
        ids = []
        seen = set()
        for raw in (player_ids or []):
            try:
                pid = int(raw)
            except (TypeError, ValueError):
                continue
            if pid in seen:
                continue
            seen.add(pid)
            ids.append(pid)
        if not ids:
            raise UserError(_('No players selected to move.'))

        players = Player.browse(ids).exists()
        if len(players) != len(ids):
            raise UserError(_('One or more players were not found.'))
        for player in players:
            if player.tournament_id.id != tournament.id:
                raise UserError(_('Player not found in this tournament.'))

        Tier = self.env['auction.player.tier'].sudo()
        target_tier = Tier.browse(target_tier_id) if target_tier_id else Tier
        if target_tier_id:
            if not target_tier.exists() or target_tier.tournament_id.id != tournament.id:
                raise UserError(_('Target tier not found in this tournament.'))

        is_icon_target = bool(target_tier and target_tier.is_an_icon_tier)

        if is_icon_target:
            team = self.env['auction.team'].sudo().browse(team_id) if team_id else False
            if not team or not team.exists():
                # Allow reorder-only when every player is already an icon with a team
                all_ok = all(
                    p.icon_player and p.assigned_team_id and p.tier_id == target_tier
                    for p in players
                )
                if not all_ok:
                    raise UserError(_('Select a team when moving players into the Reserved Tier.'))
            else:
                for player in players:
                    self._categorization_set_icon(player, team, target_tier)
        else:
            for player in players:
                if player.icon_player:
                    self._categorization_clear_icon(player)
                player.write({'tier_id': target_tier.id if target_tier else False})

        ordered_ids = []
        if column_orders:
            for col in column_orders:
                ordered_ids.extend(col.get('player_ids') or [])
        else:
            tiers = Tier.search([('tournament_id', '=', tournament.id)], order='sequence asc, id asc')
            all_players = Player.search(
                [('tournament_id', '=', tournament.id)],
                order='sl_no asc, id asc',
            )
            move_set = set(ids)
            for tier in tiers:
                col_ids = [
                    p.id for p in all_players
                    if p.tier_id.id == tier.id and p.id not in move_set
                ]
                if target_tier and tier.id == target_tier.id:
                    pos = 0 if index is None else max(0, min(int(index), len(col_ids)))
                    col_ids[pos:pos] = ids
                ordered_ids.extend(col_ids)
            unassigned = [
                p.id for p in all_players
                if not p.tier_id and p.id not in move_set
            ]
            if not target_tier_id:
                pos = 0 if index is None else max(0, min(int(index), len(unassigned)))
                unassigned[pos:pos] = ids
            ordered_ids.extend(unassigned)

        unique_ordered = []
        seen_ord = set()
        for pid in ordered_ids:
            if pid not in seen_ord:
                seen_ord.add(pid)
                unique_ordered.append(pid)

        self._categorization_resequence(tournament, unique_ordered)
        return self.categorization_bootstrap(tournament.id)

    @api.model
    def categorization_reorder(self, tournament_id, column_orders):
        """Persist board order (same-tier or cross-tier already applied client-side).

        For cross-tier moves that are not icon, callers should use
        ``categorization_move_player``. This method only rewrites ``sl_no``
        (and optionally syncs tier_id from column membership for non-icon).
        """
        tournament = self._categorization_tournament(tournament_id)
        Player = self.env['auction.team.player'].sudo()
        Tier = self.env['auction.player.tier'].sudo()

        ordered_ids = []
        for col in (column_orders or []):
            tier_id = col.get('tier_id') or False
            player_ids = col.get('player_ids') or []
            tier = Tier.browse(tier_id) if tier_id else Tier
            if tier_id and (not tier.exists() or tier.tournament_id.id != tournament.id):
                raise UserError(_('Invalid tier in reorder payload.'))
            if tier and tier.is_an_icon_tier:
                # Do not silently change icon assignment here — only order
                ordered_ids.extend(player_ids)
                continue
            for pid in player_ids:
                player = Player.browse(pid)
                if not player.exists() or player.tournament_id.id != tournament.id:
                    continue
                if player.icon_player:
                    continue
                if (player.tier_id.id if player.tier_id else False) != (tier_id or False):
                    player.write({'tier_id': tier_id or False})
            ordered_ids.extend(player_ids)

        seen = set()
        unique_ordered = []
        for pid in ordered_ids:
            if pid not in seen:
                seen.add(pid)
                unique_ordered.append(pid)
        self._categorization_resequence(tournament, unique_ordered)
        return self.categorization_bootstrap(tournament.id)

    @api.model
    def categorization_create_tier(
        self, tournament_id, name, color=None, is_an_icon_tier=False,
        mystery=False,
    ):
        """Create a new player tier from the categorization board."""
        tournament = self._categorization_tournament(tournament_id)
        name = (name or '').strip()
        if not name:
            raise UserError(_('Tier name is required.'))
        Tier = self.env['auction.player.tier'].sudo()
        allowed = {c[0] for c in Tier._fields['color'].selection}
        if not color or color not in allowed:
            color = '#3498db'
        last = Tier.search(
            [('tournament_id', '=', tournament.id)],
            order='sequence desc, id desc',
            limit=1,
        )
        sequence = (last.sequence or 0) + 10 if last else 10
        Tier.create({
            'name': name,
            'color': color,
            'is_an_icon_tier': bool(is_an_icon_tier),
            'mystery': bool(mystery),
            'sequence': sequence,
            'tournament_id': tournament.id,
        })
        return self.categorization_bootstrap(tournament.id)

    @api.model
    def categorization_reorder_tiers(self, tournament_id, tier_ids_ordered):
        """Persist left-to-right tier order from the categorization board."""
        tournament = self._categorization_tournament(tournament_id)
        Tier = self.env['auction.player.tier'].sudo()
        ordered = []
        seen = set()
        for raw in (tier_ids_ordered or []):
            try:
                tid = int(raw)
            except (TypeError, ValueError):
                continue
            if tid in seen:
                continue
            seen.add(tid)
            ordered.append(tid)
        tiers = Tier.browse(ordered).exists()
        by_id = {t.id: t for t in tiers}
        seq = 10
        for tid in ordered:
            tier = by_id.get(tid)
            if not tier or tier.tournament_id.id != tournament.id:
                continue
            tier.sequence = seq
            seq += 10
        return self.categorization_bootstrap(tournament.id)

    @api.model
    def categorization_resequence_by_tiers(self, tournament_id, column_orders=None):
        """Renumber player ``sl_no`` from tier order, then order within each tier.

        Auction sequence becomes: Tier 1 players (top→bottom), Tier 2, …,
        then Unassigned (if any). Within a tier, current board / ``sl_no`` order
        is kept unless ``column_orders`` is provided.
        """
        tournament = self._categorization_tournament(tournament_id)
        Player = self.env['auction.team.player'].sudo()
        Tier = self.env['auction.player.tier'].sudo()

        ordered_ids = []
        if column_orders:
            for col in column_orders:
                ordered_ids.extend(col.get('player_ids') or [])
        else:
            tiers = Tier.search(
                [('tournament_id', '=', tournament.id)],
                order='sequence asc, id asc',
            )
            players = Player.search(
                [('tournament_id', '=', tournament.id)],
                order='sl_no asc, id asc',
            )
            for tier in tiers:
                ordered_ids.extend(
                    players.filtered(lambda p, t=tier: p.tier_id.id == t.id).ids
                )
            ordered_ids.extend(players.filtered(lambda p: not p.tier_id).ids)

        unique_ordered = []
        seen = set()
        for pid in ordered_ids:
            if pid not in seen:
                seen.add(pid)
                unique_ordered.append(pid)

        # Also sync tier.sequence from column_orders when provided
        if column_orders:
            tier_ids = [
                col.get('tier_id') for col in column_orders
                if col.get('tier_id')
            ]
            if tier_ids:
                self.categorization_reorder_tiers(tournament.id, tier_ids)

        count = self._categorization_resequence(tournament, unique_ordered)
        data = self.categorization_bootstrap(tournament.id)
        data['resequence_count'] = count
        return data

    def action_register_player(self):
        """Open the single-player registration wizard for this tournament."""
        self.ensure_one()
        if not isinstance(self.id, int):
            raise UserError(_('Save the tournament first, then register a player.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Register Player — %s') % self.name,
            'res_model': 'auction.player.register.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }

    @api.model
    def get_social_preview(self, page_key=None, tournament=None):
        """QWeb-safe Open Graph dict for the initial HTML response."""
        from odoo.addons.auction_module.services import social_preview as seo
        rec = tournament if tournament else self
        try:
            if rec and getattr(rec, 'ids', None):
                rec = rec[:1]
            else:
                rec = self.env['auction.tournament']
            return seo.build_preview(rec, page_key or 'home')
        except Exception:
            _logger.exception('social preview metadata failed')
            return seo.build_preview(self.env['auction.tournament'], 'home')

    @api.model
    def get_brand_favicon_url(self, db_name=None):
        """Same tab icon the backend WebClient sets after login.

        Odoo ``web/static/src/start.js`` overwrites every ``link[rel*=icon]``
        to ``/web/image/res.company/{id}/favicon``. Frontend pages must use
        that same URL or the tab will not match.
        """
        from odoo.addons.auction_module.services import social_preview as seo
        try:
            company = self.env.company if self.env.company else self.env['res.company']
            if not company or not company.id:
                company = self.env['res.company'].sudo().search([], limit=1)
            if company and company.id:
                # 64px PNG. The full company image is too large for a tab icon,
                # so browsers ignore it and keep /favicon.ico (the old gavel).
                return '/web/image/res.company/%s/favicon/64x64?v=3' % company.id
        except Exception:
            _logger.exception('get_brand_favicon_url failed')
        return seo.DEFAULT_FAVICON

    @api.model
    def get_brand_favicon_absolute_url(self, db_name=None):
        """Absolute favicon URL for link-preview crawlers."""
        from odoo.addons.auction_module.services import social_preview as seo
        try:
            return seo.brand_favicon_absolute_url(self.env, db_name=db_name)
        except Exception:
            _logger.exception('get_brand_favicon_absolute_url failed')
            return seo.DEFAULT_FAVICON

    # ── Dashboard Tournament Settings (user page, not admin form) ─────────

    _USER_SETTINGS_ACTIONS = {
        'action_toggle_registration',
        'action_toggle_live_board',
        'action_toggle_live_board_code_protected',
        'action_register_player',
        'action_upload_players',
        'action_export_sold_unsold',
        'action_print_player_cards',
        'action_open_player_categorization',
        'action_remove_duplicates',
        'action_view_registered_players',
        'action_view_auction_players',
        'action_view_sold_players',
        'action_open_squad_view',
        'action_view_icon_players',
        'action_view_unsold_players',
        'action_view_jersey_players',
        'action_view_deleted_players',
        'action_set_auction_rules',
        'action_view_auction_rules',
        'action_download_top_bid_posters',
        'action_download_auction_rules',
        'action_download_icon_player_posters',
        'action_upload_teams',
        'action_open_expose_contact_privacy_wizard',
        'action_remask_player_contact',
        'action_open_registration_link',
        'action_open_admin_registration_link',
        'action_open_payment_tracker',
        'action_open_projector_link',
        'action_open_youtube_overlay',
        'action_open_youtube_watch',
        'action_open_live_board',
        'action_open_bid_summary',
        'action_open_squad_display',
        'action_open_revoke_transactions',
        'action_open_pool_generator',
        'action_share_whatsapp',
        'action_open_rename_wizard',
        'action_user_settings_teams',
        'action_user_settings_team_auction',
        'action_user_settings_add_team',
        'action_add_team_ai',
        'action_user_settings_tiers',
        'action_user_settings_tier_players',
        'action_user_settings_advertisers',
        'action_user_settings_attributes',
    }

    _USER_SETTINGS_WRITE = {
        'logo',
        'venue', 'auction_date', 'auction_venue',
        'tournament_dates', 'tournament_date',
        'payment_qr_image', 'payment_instruction', 'payment_proof_required',
        'poster_image', 'social_share_image', 'youtube_url',
        'registration_open', 'live_board_active', 'live_board_code_protected',
        'live_bid_sound', 'sold_coin_sound',
        'publish_registration_on_website',
        'publish_live_board_on_website',
        'sold_display_seconds', 'next_player_countdown',
        'owner_bid_timer_seconds',
        'automatic_sold_unsold',
        'enable_jersey_section', 'enable_track_section', 'point_unit_id',
        'whatsapp_group_link',
    }

    def _user_settings_img(self, rec, field):
        if not rec or not rec.id:
            return False
        Model = rec.env[rec._name].sudo().with_context(
            auction_skip_tournament_security=True,
            active_test=False,
        )
        if not Model.search_count([('id', '=', rec.id), (field, '!=', False)]):
            return False
        unique = ''
        if rec.write_date:
            unique = '?unique=%s' % int(rec.write_date.timestamp())
        return '/auction/public/image/%s/%s/%s%s' % (rec._name, rec.id, field, unique)

    def action_user_settings_teams(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Auction Teams — %s') % (self.name or ''),
            'res_model': 'auction.team',
            'view_mode': 'kanban,tree,form',
            'domain': [('tournament_id', '=', self.id)],
            'context': {'default_tournament_id': self.id},
        }

    def action_user_settings_team_auction(self):
        """Open the team edit popup (name, logo, owner name, owner photo)."""
        self.ensure_one()
        team_id = self.env.context.get('settings_team_id')
        try:
            team_id = int(team_id)
        except (TypeError, ValueError):
            team_id = 0
        if not team_id:
            raise UserError(_('Select a team.'))
        team = self.env['auction.team'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).browse(team_id).exists()
        if not team or team.tournament_id.id != self.id:
            raise UserError(_('Select a team from this tournament.'))
        view = self.env.ref(
            'auction_module.view_auction_team_quick_form',
            raise_if_not_found=False,
        )
        return {
            'type': 'ir.actions.act_window',
            'name': _('Edit Team'),
            'res_model': 'auction.team',
            'res_id': team.id,
            'view_mode': 'form',
            'views': [(view.id, 'form')] if view else [(False, 'form')],
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
                'form_view_initial_mode': 'edit',
            },
        }

    def action_user_settings_tier_players(self):
        """Open players belonging to one tier (from Tournament Settings)."""
        self.ensure_one()
        tier_id = self.env.context.get('settings_tier_id')
        try:
            tier_id = int(tier_id)
        except (TypeError, ValueError):
            tier_id = 0
        if not tier_id:
            raise UserError(_('Select a tier.'))
        tier = self.env['auction.player.tier'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).browse(tier_id).exists()
        if not tier or tier.tournament_id.id != self.id:
            raise UserError(_('Select a tier from this tournament.'))
        ctx = {
            'default_tournament_id': self.id,
            'default_tier_id': tier.id,
            'search_default_tier_id': tier.id,
        }
        if not self.active:
            ctx['active_test'] = False
        return {
            'type': 'ir.actions.act_window',
            'name': _('Players — %s') % (tier.name or _('Tier')),
            'res_model': 'auction.team.player',
            'view_mode': 'kanban,tree,form',
            'views': [
                (self.env.ref('auction_module.view_auction_team_player_kanban').id, 'kanban'),
                (self.env.ref('auction_module.view_auction_team_player_tree').id, 'tree'),
                (self.env.ref('auction_module.view_auction_team_player_form').id, 'form'),
            ],
            'domain': [
                ('tournament_id', '=', self.id),
                ('tier_id', '=', tier.id),
            ],
            'context': ctx,
        }

    def action_user_settings_add_team(self):
        self.ensure_one()
        view = self.env.ref(
            'auction_module.view_auction_team_quick_form',
            raise_if_not_found=False,
        )
        action = {
            'type': 'ir.actions.act_window',
            'name': _('Add Team'),
            'res_model': 'auction.team',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }
        if view:
            action['views'] = [(view.id, 'form')]
        return action

    def action_user_settings_tiers(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Tiers — %s') % (self.name or ''),
            'res_model': 'auction.player.tier',
            'view_mode': 'tree,form',
            'domain': [('tournament_id', '=', self.id)],
            'context': {'default_tournament_id': self.id},
        }

    def action_user_settings_advertisers(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Advertisers — %s') % (self.name or ''),
            'res_model': 'auction.advertiser',
            'view_mode': 'tree,form',
            'domain': [('tournament_id', '=', self.id)],
            'context': {'default_tournament_id': self.id},
        }

    def action_user_settings_attributes(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Football extra labels — %s') % (self.name or ''),
            'res_model': 'auction.tournament.attribute.label',
            'view_mode': 'tree,form',
            'domain': [('tournament_id', '=', self.id)],
            'context': {'default_tournament_id': self.id},
        }

    @api.model
    def get_user_settings_payload(self, tournament_id=None):
        """Payload for the dashboard Tournament Settings client page.

        Always follow the navbar working tournament when the user can switch,
        so a tournament change is reflected here instead of a stale open-id.
        """
        rec = self.browse()
        getter = getattr(self.env.user, 'get_working_tournament', None)
        if callable(getter):
            try:
                rec = getter()
            except Exception:
                rec = self.browse()
        if not rec:
            rec = self.env.user.tournament_id
        if not rec and tournament_id:
            try:
                rec = self.browse(int(tournament_id)).exists()
            except (TypeError, ValueError):
                rec = self.browse()
        if not rec:
            return {'ok': False, 'error': _('No tournament found for this user.')}

        rec.ensure_one()
        rec = rec.with_context(
            default_tournament_id=rec.id,
            active_model='auction.tournament',
            active_id=rec.id,
            active_ids=[rec.id],
        )
        rec.check_access_rights('read')
        rec.check_access_rule('read')
        can_write = True
        try:
            rec.check_access_rights('write')
            rec.check_access_rule('write')
        except Exception:
            can_write = False

        algo = dict(rec._fields['player_appearance_algorithm'].selection).get(
            rec.player_appearance_algorithm or '', rec.player_appearance_algorithm or ''
        )
        theme = dict(rec._fields['player_display_template'].selection).get(
            rec.player_display_template or '', rec.player_display_template or ''
        )
        sport = dict(rec._fields['tournament_type'].selection).get(
            rec.tournament_type or '', rec.tournament_type or ''
        )
        organizers = []
        if rec.organizer_uid:
            organizers.append(rec.organizer_uid.name)
        organizers.extend([u.name for u in rec.organizer_uids if u.name not in organizers])

        locations = []
        Location = self.env['auction.location']
        if Location.check_access_rights('read', raise_exception=False):
            for loc in Location.search([], limit=200):
                locations.append({
                    'id': loc.id,
                    'name': (getattr(loc, 'complete_name', None) or loc.name or '').strip(),
                })

        team_recs = rec._tournament_team_records()
        Auction = self.env['auction.auction'].sudo().with_context(
            auction_skip_tournament_security=True,
        )
        auctions = Auction.search([('tournament_id', '=', rec.id)])
        auctions.mapped('player_ids')
        auction_by_team = {
            auction.team_id.id: auction for auction in auctions if auction.team_id
        }
        teams = []
        for team in team_recs:
            auction = auction_by_team.get(team.id)
            teams.append({
                'id': team.id,
                'name': team.name or '',
                'manager': team.manager or '',
                'logo_url': self._user_settings_img(team, 'logo'),
                'owner_photo_url': self._user_settings_img(team, 'owner_photo'),
                'auction_id': auction.id if auction else False,
                'squad_count': len(auction.player_ids) if auction else 0,
            })
        team_count = len(team_recs)
        tiers = []
        tier_recs = self.env['auction.player.tier'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).search([('tournament_id', '=', rec.id)])
        for tier in tier_recs.sorted(lambda t: t.sequence or 0):
            allow_reg = (
                not bool(tier.is_an_icon_tier) and not bool(tier.mystery)
            )
            tiers.append({
                'id': tier.id,
                'name': tier.name or '',
                'description': tier.description or '',
                'sequence': tier.sequence,
                'color': tier.color or '#3498db',
                'icon': bool(tier.is_an_icon_tier),
                'mystery': bool(tier.mystery),
                'allow_registration': allow_reg,
                'registration_slug': tier.registration_slug or '',
                'registration_url': tier.registration_url or '',
                'max_registrations': tier.max_registrations or 0,
                'registered_count': tier.registered_count or 0,
            })
        tier_color_options = [
            {'value': value, 'label': label}
            for value, label in self.env['auction.player.tier']._fields['color'].selection
        ]
        advertisers = []
        for ad in rec.advertiser_ids:
            advertisers.append({
                'id': ad.id,
                'name': ad.name or '',
                'active': bool(ad.active),
            })

        jersey_count = 0
        if rec.enable_jersey_section:
            jersey_count = self.env['auction.team.player'].search_count([
                ('tournament_id', '=', rec.id),
                ('state', 'not in', ['draft', 'unsold']),
            ])

        point_unit = ''
        point_unit_id = False
        if rec.point_unit_id:
            point_unit_id = rec.point_unit_id.id
            point_unit = rec.point_unit_id.name or getattr(rec.point_unit_id, 'symbol', '') or ''
        point_units = []
        for unit in self.env['auction.point.unit'].sudo().search([]):
            point_units.append({
                'id': unit.id,
                'name': unit.name or '',
                'symbol': unit.symbol or '',
            })

        return {
            'ok': True,
            'can_write': can_write,
            'id': rec.id,
            'name': rec.name or '',
            'code': rec.tournament_code or '',
            'description': rec.description or '',
            'sport': sport,
            'sport_key': rec.tournament_type or '',
            'theme': theme,
            'theme_key': rec.player_display_template or '',
            'logo_url': self._user_settings_img(rec, 'logo'),
            'registration_open': bool(rec.registration_open),
            'live_board_active': bool(rec.live_board_active),
            'live_board_code_protected': bool(rec.live_board_code_protected),
            'live_bid_sound': bool(rec.live_bid_sound),
            'sold_coin_sound': bool(rec.sold_coin_sound),
            'subscription_paid': bool(rec.subscription_paid),
            'has_teams': bool(team_count),
            'has_auction_rules': bool(rec.has_auction_rules),
            'has_poster': bool(rec.poster_image),
            'has_payment_qr': bool(rec.payment_qr_image),
            'registered': rec.registered_player_count or 0,
            'max_registrations': rec.max_registrations or 0,
            'auction_players': rec.auction_player_count or 0,
            'sold': rec.sold_player_count or 0,
            'icon': rec.icon_player_count or 0,
            'unsold': rec.unsold_player_count or 0,
            'deleted': rec.deleted_player_count or 0,
            'jersey': jersey_count,
            'team_count': team_count,
            'enable_jersey': bool(rec.enable_jersey_section),
            'enable_track': bool(rec.enable_track_section),
            'appearance': algo,
            'sold_seconds': rec.sold_display_seconds or 0,
            'next_countdown': rec.next_player_countdown or 0,
            'owner_bid_timer_seconds': int(getattr(rec, 'owner_bid_timer_seconds', 0) or 0),
            'automatic_sold_unsold': bool(rec.automatic_sold_unsold),
            'preset_points': rec.preset_points or '',
            'point_unit': point_unit,
            'point_unit_id': point_unit_id,
            'point_units': point_units,
            'enable_org_id': bool(rec.enable_org_id_registration),
            'show_capacity': bool(rec.show_registration_capacity),
            'show_registered': bool(rec.show_registered_players),
            'show_icon_reg': bool(rec.show_registration_icon_players),
            'publish_registration_on_website': bool(rec.publish_registration_on_website),
            'publish_live_board_on_website': bool(rec.publish_live_board_on_website),
            'expose_org_id': bool(rec.expose_registered_org_id),
            'expose_address': bool(rec.expose_registered_address),
            'address_required': bool(rec.player_address_required),
            'expose_contact': bool(rec.expose_player_contact),
            'dates': [fields.Date.to_string(d) for d in rec._iter_tournament_dates()],
            'dates_display': rec.format_tournament_dates() or '',
            'venue_id': rec.venue.id if rec.venue else False,
            'venue_name': rec.get_venue_label() if rec.venue else '',
            'auction_date': rec.auction_date.isoformat() if rec.auction_date else '',
            'auction_venue': rec.auction_venue or '',
            'organizers': organizers,
            'organizer_contact': rec.organizer_contact or '',
            'payment_instruction': rec.payment_instruction or '',
            'payment_proof_required': bool(rec.payment_proof_required),
            'poster_url': self._user_settings_img(rec, 'poster_image'),
            'social_url': self._user_settings_img(rec, 'social_share_image'),
            'payment_qr_url': self._user_settings_img(rec, 'payment_qr_image'),
            'youtube_url': rec.youtube_url or '',
            'whatsapp_group_link': rec.whatsapp_group_link or '',
            'urls': {
                'registration': rec.registration_url or '',
                'whatsapp': rec.whatsapp_group_link or '',
                'admin_registration': rec.admin_registration_url or '',
                'payment': rec.payment_tracker_url or '',
                'projector': rec.projector_url or '',
                'live_board': rec.live_board_url or '',
                'bid_summary': rec.bid_summary_url or '',
                'squad_view': rec.squad_view_url or '',
                'youtube_overlay': rec.youtube_overlay_url or '',
                'youtube_watch': rec.youtube_watch_url or '',
            },
            'teams': teams,
            'tiers': tiers,
            'tier_color_options': tier_color_options,
            'advertisers': advertisers,
            'locations': locations,
            'show_pools': self.env.user.has_group(
                'auction_module.group_auction_pool_generator'
            ),
            'show_football_attrs': rec.tournament_type == 'football',
        }

    def _regular_registration_tiers(self):
        """Non-icon, non-mystery tiers that can have dedicated register URLs."""
        self.ensure_one()
        return self.tier_ids.filtered(
            lambda t: not t.is_an_icon_tier and not t.mystery
        )

    def _tier_registration_limits_breakdown(self, regular):
        """Human-readable 'Name: N' list for validation messages."""
        parts = []
        for tier in regular.sorted(lambda t: (t.sequence or 0, t.id)):
            parts.append('%s: %s' % (tier.name or 'Tier', tier.max_registrations or 0))
        return ', '.join(parts) if parts else '(none)'

    @api.constrains(
        'projector_screen_idle_min',
        'live_board_screen_idle_min',
        'bid_summary_screen_idle_min',
    )
    def _check_screen_idle_minutes(self):
        for rec in self:
            for fname in (
                'projector_screen_idle_min',
                'live_board_screen_idle_min',
                'bid_summary_screen_idle_min',
            ):
                if (rec[fname] or 0) < 0:
                    raise ValidationError(_(
                        'Screen idle minutes cannot be negative. Use 0 to keep the screen awake.'
                    ))

    def _check_tier_registration_limits_sum(self):
        """Enforce per-tier max vs tournament max for regular categories.

        - Always block when the sum exceeds the tournament max.
        - Require an exact match only when every regular tier has a limit > 0
          (so mid-edit / one-tier-at-a-time saves with remaining zeros are OK).
        - Skip entirely when context ``skip_tier_registration_limit_check`` is set
          (batch updates apply all values first, then check once).
        """
        if self.env.context.get('skip_tier_registration_limit_check'):
            return
        require_exact = self.env.context.get(
            'require_tier_registration_limit_exact', False,
        )
        for tournament in self:
            max_reg = tournament.max_registrations or 0
            if max_reg <= 0:
                continue
            regular = tournament._regular_registration_tiers()
            if not regular:
                continue
            total = sum(regular.mapped('max_registrations'))
            if total <= 0:
                continue
            breakdown = tournament._tier_registration_limits_breakdown(regular)
            if total > max_reg:
                raise ValidationError(_(
                    'Per-tier Max Registrations for regular categories '
                    '(%(breakdown)s) add up to %(sum)s, which exceeds the '
                    'tournament Max Registrations (%(max)s). '
                    'Icon and Mystery tiers are excluded.'
                ) % {
                    'max': max_reg,
                    'sum': total,
                    'breakdown': breakdown,
                })
            has_unset = any((t.max_registrations or 0) <= 0 for t in regular)
            if has_unset and not require_exact:
                # Still configuring — do not require a full sum yet.
                continue
            if total != max_reg:
                raise ValidationError(_(
                    'Per-tier Max Registrations for regular categories must add up '
                    'to the tournament Max Registrations (%(max)s). '
                    'Current sum is %(sum)s (%(breakdown)s). '
                    'Icon and Mystery tiers are excluded.'
                ) % {
                    'max': max_reg,
                    'sum': total,
                    'breakdown': breakdown,
                })

    @api.constrains('max_registrations')
    def _constrain_tier_registration_limits_sum(self):
        self._check_tier_registration_limits_sum()

    def _save_user_settings_tier_limits(self, limits):
        """Update max_registrations on regular tiers from the settings page."""
        self.ensure_one()
        if not isinstance(limits, dict):
            return
        Tier = self.env['auction.player.tier'].sudo().with_context(
            auction_skip_tournament_security=True,
            skip_tier_registration_limit_check=True,
        )
        wrote = False
        for raw_id, raw_max in limits.items():
            try:
                tier_id = int(raw_id)
                max_reg = int(raw_max or 0)
            except (TypeError, ValueError):
                continue
            tier = Tier.browse(tier_id).exists()
            if not tier or tier.tournament_id.id != self.id:
                continue
            if tier.is_an_icon_tier or tier.mystery:
                continue
            tier.write({'max_registrations': max(0, max_reg)})
            wrote = True
        if wrote:
            # Soft check after batch: exact sum only when every regular tier
            # already has a limit > 0 (over-allocation always blocked).
            self._check_tier_registration_limits_sum()

    def _save_user_settings_tiers(self, edits):
        """Update tier attributes from Tournament Settings (Teams page)."""
        self.ensure_one()
        if not isinstance(edits, dict):
            return
        Tier = self.env['auction.player.tier'].sudo().with_context(
            auction_skip_tournament_security=True,
            skip_tier_registration_limit_check=True,
        )
        allowed_colors = {
            value for value, _label in Tier._fields['color'].selection
        }
        wrote = False
        for raw_id, raw_vals in edits.items():
            try:
                tier_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if not isinstance(raw_vals, dict):
                continue
            tier = Tier.browse(tier_id).exists()
            if not tier or tier.tournament_id.id != self.id:
                continue
            write_vals = {}
            if 'name' in raw_vals:
                name = (raw_vals.get('name') or '').strip()
                if name:
                    write_vals['name'] = name
            if 'description' in raw_vals:
                write_vals['description'] = (raw_vals.get('description') or '').strip() or False
            if 'color' in raw_vals:
                color = raw_vals.get('color') or '#3498db'
                if color in allowed_colors:
                    write_vals['color'] = color
            if 'max_registrations' in raw_vals:
                try:
                    write_vals['max_registrations'] = max(0, int(raw_vals.get('max_registrations') or 0))
                except (TypeError, ValueError):
                    pass
            if 'is_an_icon_tier' in raw_vals:
                write_vals['is_an_icon_tier'] = bool(raw_vals.get('is_an_icon_tier'))
            if 'mystery' in raw_vals:
                write_vals['mystery'] = bool(raw_vals.get('mystery'))
            if write_vals:
                tier.write(write_vals)
                wrote = True
        if wrote:
            self._check_tier_registration_limits_sum()

    def save_user_settings(self, vals):
        """Save dashboard-user writable fields only."""
        self.ensure_one()
        if not isinstance(vals, dict):
            raise UserError(_('Invalid settings payload.'))
        tier_limits = vals.get('tier_registration_limits')
        tier_edits = vals.get('tier_edits')
        write_vals = {}
        for key, value in vals.items():
            if key in ('tier_registration_limits', 'tier_edits'):
                continue
            if key not in self._USER_SETTINGS_WRITE:
                continue
            write_vals[key] = value
        if write_vals:
            self.write(write_vals)
        if tier_edits is not None:
            self._save_user_settings_tiers(tier_edits)
        elif tier_limits is not None:
            self._save_user_settings_tier_limits(tier_limits)
        return self.get_user_settings_payload(self.id)

    def call_user_settings_action(self, action_name):
        """Run an allow-listed tournament action from the settings page."""
        self.ensure_one()
        if action_name not in self._USER_SETTINGS_ACTIONS:
            raise UserError(_('Unknown settings action.'))
        rec = self.with_context(
            default_tournament_id=self.id,
            active_model='auction.tournament',
            active_id=self.id,
            active_ids=[self.id],
        )
        action = getattr(rec, action_name)()
        if isinstance(action, dict):
            ctx = dict(action.get('context') or {})
            ctx['from_user_settings'] = True
            action['context'] = ctx
            if action.get('type') == 'ir.actions.client':
                params = dict(action.get('params') or {})
                params['from_user_settings'] = True
                action['params'] = params
        return action
