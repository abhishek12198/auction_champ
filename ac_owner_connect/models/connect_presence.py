# -*- coding: utf-8 -*-
from odoo import fields, models


class ConnectPresence(models.Model):
    _name = 'ac.connect.presence'
    _description = 'Auction floor presence'
    _order = 'last_seen desc'

    session_id = fields.Many2one(
        'ac.connect.session', required=True, ondelete='cascade', index=True,
    )
    user_id = fields.Many2one(
        'res.users', required=True, ondelete='cascade', index=True,
    )
    last_seen = fields.Datetime(required=True, index=True)

    _sql_constraints = [
        ('session_user_uniq', 'unique(session_id, user_id)',
         'A user has one presence row per floor.'),
    ]
