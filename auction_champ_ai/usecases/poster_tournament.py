# -*- coding: utf-8 -*-
import json
import re

from odoo import _
from odoo.exceptions import UserError

from ..services.registry import register
from ..services.usecase import AuctionAiUseCase

_PROMPT = """You read one sports tournament poster.
Reply with JSON only. Do not use markdown.
Use an empty string, an empty list, or 0 when a value is not printed.
Do not invent a name, a date, a place, a phone number, or a player count.

{
  "name": "tournament name",
  "description": "short subtitle printed under the name, or empty",
  "tournament_dates": ["YYYY-MM-DD"],
  "auction_date": "YYYY-MM-DD or empty",
  "auction_venue": "hall or ground, or empty",
  "venue_name": "city, town, or district printed on the poster, or empty",
  "max_registrations": 0,
  "organizer_name": "or empty",
  "organizer_contact": "phone or email, or empty",
  "logo_box": {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}
}

venue_name is the place. Copy it even when it sits inside a longer line such as a stadium name.
If a known venue is listed below and that place is printed, set venue_name to that exact known line.

max_registrations is the integer printed next to Total Players, Total Slots, Max Players, Maximum Players, No. of Players, or Max Registrations.
Use 0 when none of those labels are printed.
Do not use a year, a phone number, a squad number, or a date.

logo_box is the tournament crest or badge only, not the title text and not the whole poster.
x, y, w, and h are each a decimal from 0 to 1. Never use pixels.
x and y are the top-left corner. w and h are the width and height.
If you cannot see a separate logo, use zeros.
"""


class PosterTournamentUseCase(AuctionAiUseCase):
    code = 'poster_tournament'
    label = 'Tournament poster'

    def build_messages(self, env, payload, tournament):
        image = (payload or {}).get('image_base64') or ''
        if image.startswith('data:'):
            data_url = image
        else:
            data_url = 'data:image/jpeg;base64,' + image
        if not image:
            raise UserError(_('Upload a tournament poster.'))
        system = _PROMPT
        venues = _known_venues(env)
        if venues:
            system += (
                '\n\nKnown venues. If one of these is printed on the poster, '
                'set venue_name to that exact line.\n'
                + '\n'.join('- ' + name for name in venues)
            )
        return [
            {'role': 'system', 'content': system},
            {
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': 'Read this tournament poster.'},
                    {'type': 'image_url', 'image_url': {'url': data_url}},
                ],
            },
        ]

    def parse(self, text):
        data = _load_json(text)
        name = _clean(data.get('name'), 180)
        if not name:
            raise UserError(_(
                'The poster did not include a tournament name. '
                'Use a poster that shows the name.'
            ))
        dates = _date_list(data.get('tournament_dates'))
        single = _date(data.get('tournament_date'))
        if single and single not in dates:
            dates.append(single)
        dates = sorted(dates)
        return {
            'text': text,
            'name': name,
            'description': _clean(data.get('description'), 240),
            'tournament_dates': dates,
            'auction_date': _date(data.get('auction_date')),
            'auction_venue': _clean(data.get('auction_venue'), 180),
            'venue_name': _clean(data.get('venue_name'), 180),
            'max_registrations': _count(
                data.get('max_registrations'),
                data.get('max_players'),
                data.get('total_players'),
                data.get('total_slots'),
                data.get('max_slots'),
            ),
            'organizer_name': _clean(data.get('organizer_name'), 120),
            'organizer_contact': _clean(data.get('organizer_contact'), 80),
            'logo_box': data.get('logo_box') if isinstance(data.get('logo_box'), (dict, list, tuple)) else None,
        }


def _load_json(text):
    raw = (text or '').strip()
    raw = re.sub(r'^```(?:json)?\s*', '', raw)
    raw = re.sub(r'\s*```$', '', raw)
    try:
        data = json.loads(raw)
    except ValueError:
        start = raw.find('{')
        end = raw.rfind('}')
        if start < 0 or end <= start:
            raise UserError(_('The poster could not be read. Try a clearer image.'))
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError:
            raise UserError(_('The poster could not be read. Try a clearer image.'))
    if not isinstance(data, dict):
        raise UserError(_('The poster could not be read. Try a clearer image.'))
    return data


def _known_venues(env):
    locations = env['auction.location'].sudo().search([], order='complete_name', limit=800)
    names = []
    seen = set()
    for location in locations:
        label = (location.complete_name or location.name or '').strip()
        key = label.lower()
        if len(label) < 3 or key in seen:
            continue
        seen.add(key)
        names.append(label)
    return names


def _count(*values):
    """First sensible player total. Years stored as dates and huge numbers are ignored."""
    for value in values:
        if isinstance(value, bool) or value in (None, ''):
            continue
        if isinstance(value, (int, float)):
            number = int(value)
        else:
            match = re.search(r'\d{1,5}', str(value).replace(',', ''))
            number = int(match.group(0)) if match else 0
        if 0 < number <= 20000:
            return number
    return 0


def _clean(value, limit):
    text = ' '.join(str(value or '').split())
    if not text or text.lower() in ('null', 'none', 'n/a', '-', 'empty'):
        return ''
    return text[:limit]


def _date(value):
    text = _clean(value, 32)
    if not text:
        return ''
    match = re.search(r'(\d{4}-\d{2}-\d{2})', text)
    return match.group(1) if match else ''


def _date_list(value):
    if isinstance(value, str):
        value = [part.strip() for part in value.split(',')]
    if not isinstance(value, list):
        return []
    found = []
    for item in value:
        day = _date(item)
        if day and day not in found:
            found.append(day)
    return found


register(PosterTournamentUseCase())
