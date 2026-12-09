# -*- coding: utf-8 -*-
import json
import re

from odoo import _
from odoo.exceptions import UserError

from ..services.registry import register
from ..services.usecase import AuctionAiUseCase

_PROMPT = """You read one sports team logo.
Reply with JSON only. Do not use markdown.

{"name": "team name printed on the logo"}

Use the team name written on the badge.
Do not add the words logo, team, club, or owner.
Do not invent a name that is not on the image.
If no name is readable, use an empty string.
"""


class TeamLogoUseCase(AuctionAiUseCase):
    code = 'team_logo'
    label = 'Team logo'

    def build_messages(self, env, payload, tournament):
        image = (payload or {}).get('image_base64') or ''
        if image.startswith('data:'):
            data_url = image
        else:
            data_url = 'data:image/jpeg;base64,' + image
        if not image:
            raise UserError(_('Upload a team logo.'))
        return [
            {'role': 'system', 'content': _PROMPT},
            {
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': 'Read the team name on this logo.'},
                    {'type': 'image_url', 'image_url': {'url': data_url}},
                ],
            },
        ]

    def parse(self, text):
        data = _load_json(text)
        return {
            'text': text,
            'name': _clean(data.get('name'), 70),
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
            raise UserError(_('This logo could not be read.'))
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError:
            raise UserError(_('This logo could not be read.'))
    if not isinstance(data, dict):
        raise UserError(_('This logo could not be read.'))
    return data


def _clean(value, limit):
    text = ' '.join(str(value or '').split())
    if not text or text.lower() in ('null', 'none', 'n/a', '-', 'empty', 'logo', 'team'):
        return ''
    return text[:limit]


register(TeamLogoUseCase())
