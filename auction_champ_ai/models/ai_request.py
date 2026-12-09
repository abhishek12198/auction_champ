# -*- coding: utf-8 -*-
from odoo import fields, models


class AuctionAiRequest(models.Model):
    _name = 'auction.ai.request'
    _description = 'Auction AI request'
    _order = 'id desc'
    _rec_name = 'use_case'

    use_case = fields.Char(required=True, index=True)
    tournament_id = fields.Many2one(
        'auction.tournament',
        string='Tournament',
        index=True,
        ondelete='set null',
    )
    user_id = fields.Many2one('res.users', string='User', index=True)
    provider_model = fields.Char(string='Model')
    status = fields.Selection(
        [('done', 'Done'), ('error', 'Error')],
        required=True,
        index=True,
    )
    http_status = fields.Integer(string='HTTP status')
    latency_ms = fields.Integer(string='Latency (ms)')
    prompt_chars = fields.Integer(string='Prompt length')
    request_preview = fields.Text(
        string='Prompt preview',
        help='First part of the user message. The API key is never stored.',
    )
    response_text = fields.Text(string='Reply')
    error_message = fields.Text(string='Error')
