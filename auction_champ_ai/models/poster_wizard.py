# -*- coding: utf-8 -*-
import base64
import re

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.poster_image import crop_logo, prepare_model_image

_MAX_POSTER_BYTES = 12 * 1024 * 1024
_VENUE_SPLIT = re.compile(r'\s*(?:,|/|\||\s-\s)\s*')
_VENUE_LABEL = re.compile(
    r'^(?:venue|location|city|town|place|ground|stadium|district|at)\s*[:\-]\s*',
    re.IGNORECASE,
)


class AuctionAiPosterWizard(models.TransientModel):
    _name = 'auction.ai.poster.wizard'
    _description = 'Create a tournament from a poster'

    poster = fields.Binary(
        string='Tournament poster',
        required=True,
        help='The poster image. Submit reads it and opens the tournament '
             'form with those details filled in, ready to complete and save.',
    )

    def action_submit(self):
        self.ensure_one()
        if not self.env.user.has_group('auction_module.group_auction_group'):
            raise AccessError(_('Only an auction user can create a tournament from a poster.'))
        raw = _decode(self.poster)
        if not raw:
            raise UserError(_('Upload a tournament poster.'))
        if len(raw) > _MAX_POSTER_BYTES:
            raise UserError(_('The poster is larger than 12 MB. Use a smaller image.'))
        try:
            model_image = prepare_model_image(raw)
        except (OSError, ValueError):
            raise UserError(_('Upload a poster image, such as a JPG or PNG.'))
        result = self.env['auction.ai.service'].run(
            'poster_tournament',
            {'image_base64': base64.b64encode(model_image).decode('ascii')},
            min_timeout=60,
            min_max_tokens=800,
        )
        data = result.get('data') or {}
        tournament = self._create_tournament(raw, data)
        request_id = result.get('request_id')
        if request_id:
            self.env['auction.ai.request'].sudo().browse(request_id).write({
                'tournament_id': tournament.id,
            })
        view = self.env.ref('auction_module.view_auction_tournament_form')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Tournament'),
            'res_model': 'auction.tournament',
            'res_id': tournament.id,
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'target': 'current',
            'context': {
                'form_view_initial_mode': 'edit',
                'ac_setup_wizard': True,
                'ac_setup_step': 'header',
            },
        }

    def _create_tournament(self, raw, data):
        dates = list(data.get('tournament_dates') or [])
        auction_date = data.get('auction_date') or ''
        if not dates and auction_date:
            dates = [auction_date]
        description = data.get('description') or ''
        logo = crop_logo(raw, data.get('logo_box'))
        venue = self._match_venue(data.get('venue_name'), data.get('auction_venue'))
        max_registrations = int(data.get('max_registrations') or 0)
        vals = {
            'name': data.get('name'),
            'description': description or data.get('name'),
            'poster_image': base64.b64encode(raw),
            'ac_setup_pending': True,
            'ai_from_poster': True,
            'ai_gap_description': not description,
            'ai_gap_dates': not dates,
            'ai_gap_venue': not venue,
            'ai_gap_auction_date': not auction_date,
            'ai_gap_auction_venue': not data.get('auction_venue'),
            'ai_gap_organizer_name': not data.get('organizer_name'),
            'ai_gap_organizer_contact': not data.get('organizer_contact'),
            'ai_gap_logo': not logo,
            'ai_gap_max_registrations': not max_registrations,
        }
        if dates:
            vals['tournament_dates'] = ','.join(dates)
            vals['tournament_date'] = dates[0]
        if auction_date:
            vals['auction_date'] = auction_date
        if data.get('auction_venue'):
            vals['auction_venue'] = data['auction_venue']
        if data.get('organizer_name'):
            vals['organizer_name'] = data['organizer_name']
        if data.get('organizer_contact'):
            vals['organizer_contact'] = data['organizer_contact']
        if venue:
            vals['venue'] = venue.id
        if max_registrations:
            vals['max_registrations'] = max_registrations
        if logo:
            vals['logo'] = base64.b64encode(logo)
        Tournament = self.env['auction.tournament']
        vals = Tournament._ac_organizer_vals(vals)
        if Tournament.check_access_rights('create', raise_exception=False):
            return Tournament.create(vals)
        tournament = Tournament.sudo().create(vals)
        self._give_user_the_tournament(tournament)
        return tournament

    def _give_user_the_tournament(self, tournament):
        """Auction users cannot create tournaments directly.

        The poster path creates the row for them and assigns it, so the
        tournament list and the form open on their own event.
        """
        user = self.env.user
        vals = {}
        if tournament not in user.tournament_ids:
            vals['tournament_ids'] = [(4, tournament.id)]
        if not user.tournament_id:
            vals['tournament_id'] = tournament.id
        if vals:
            user.sudo().write(vals)

    def _match_venue(self, *phrases):
        """Pick a Location Master row when the poster names that place.

        Exact names win. A city printed inside a longer line, such as
        "Kanteerava Stadium, Bengaluru", still matches Bengaluru.
        A shorter name that is only a prefix, such as Chen inside Chennai, does not.
        """
        locations = self.env['auction.location'].sudo().search([])
        if not locations:
            return locations
        cleaned = _venue_phrases(*phrases)
        if not cleaned:
            return locations.browse()
        best = locations.browse()
        best_score = 0
        best_length = 0
        for location in locations:
            labels = [location.name or '', location.complete_name or '']
            score = 0
            for phrase in cleaned:
                for label in labels:
                    score = max(score, _venue_score(phrase, label))
            length = len((location.complete_name or location.name or '').strip())
            if score > best_score or (score == best_score and score and length > best_length):
                best = location
                best_score = score
                best_length = length
        if best_score < 60:
            return locations.browse()
        return best


def _venue_phrases(*values):
    phrases = []
    seen = set()
    for raw in values:
        text = ' '.join(str(raw or '').split())
        if not text:
            continue
        parts = [text]
        parts.extend(part for part in _VENUE_SPLIT.split(text) if part)
        for part in parts:
            part = _VENUE_LABEL.sub('', part).strip(' .:-')
            key = part.lower()
            if len(part) < 3 or key in seen:
                continue
            seen.add(key)
            phrases.append(part)
    return phrases


def _venue_score(phrase, label):
    phrase = ' '.join((phrase or '').split()).lower()
    label = ' '.join((label or '').split()).lower()
    if len(phrase) < 3 or len(label) < 3:
        return 0
    if phrase == label:
        return 100 + len(label)
    # "Hall" inside "Town Hall" is not a city. An exact Location name still matches above.
    if phrase in _GENERIC_PLACES or label in _GENERIC_PLACES:
        return 0
    if len(label) >= 4 and _has_word(phrase, label):
        return 60 + len(label)
    if len(phrase) >= 4 and _has_word(label, phrase):
        return 60 + len(phrase)
    return 0


_GENERIC_PLACES = {
    'hall', 'ground', 'stadium', 'city', 'town', 'venue', 'club', 'park',
    'court', 'indoor', 'outdoor', 'sports', 'sport', 'arena', 'complex',
    'association', 'academy', 'school', 'college', 'university', 'nagar',
}


def _has_word(text, word):
    return re.search(r'(?<!\w)' + re.escape(word) + r'(?!\w)', text) is not None


def _decode(value):
    if not value:
        return b''
    if isinstance(value, bytes):
        try:
            value = value.decode('ascii')
        except UnicodeDecodeError:
            return value
    if isinstance(value, str) and value.startswith('data:') and ',' in value:
        value = value.split(',', 1)[1]
    try:
        return base64.b64decode(value)
    except Exception:
        return b''
