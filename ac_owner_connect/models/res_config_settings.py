# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ac_connect_livekit_url = fields.Char(
        string='LiveKit URL',
        config_parameter='ac_owner_connect.livekit_url',
        help='Browser URL of your LiveKit server, for example wss://livekit.example.com. '
             'Environment variable LIVEKIT_URL overrides this value.',
    )
    ac_connect_livekit_api_url = fields.Char(
        string='LiveKit API URL',
        config_parameter='ac_owner_connect.livekit_api_url',
        help='Server-side HTTP URL used by Odoo, for example http://127.0.0.1:7880. '
             'Leave empty to derive it from the LiveKit URL.',
    )
    ac_connect_livekit_api_key = fields.Char(
        string='LiveKit API key',
        config_parameter='ac_owner_connect.livekit_api_key',
        help='Environment variable LIVEKIT_API_KEY overrides this value.',
    )
    ac_connect_livekit_api_secret = fields.Char(
        string='LiveKit API secret',
        config_parameter='ac_owner_connect.livekit_api_secret',
        help='Never sent to the browser. Environment variable LIVEKIT_API_SECRET overrides this value.',
    )
