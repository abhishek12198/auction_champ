# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AuctionAiConfig(models.TransientModel):
    """Form under Auction Settings. Values live in ir.config_parameter."""

    _name = 'auction.ai.config'
    _description = 'Auction AI settings'

    enabled = fields.Boolean(
        string='Enable AI',
        default=False,
        help='When this is off, use cases refuse to run. Test connection still runs.',
    )
    base_url = fields.Char(
        string='Base URL',
        default='https://generativelanguage.googleapis.com/v1beta/openai',
        required=True,
        help='Gemini free tier. Leave this unless you point at another host. '
             'http:// is accepted only for localhost.',
    )
    api_key = fields.Char(
        string='API key',
        help='Free key from Google AI Studio (aistudio.google.com/apikey). '
             'No credit purchase. Stored as a system parameter and not written to the request log.',
    )
    model_name = fields.Char(
        string='Model',
        default='gemini-3.5-flash-lite',
        required=True,
        help='Free Gemini model that can read text and poster images.',
    )
    timeout = fields.Integer(
        string='Timeout (seconds)',
        default=20,
        required=True,
        help='How long one call may wait. 5 to 60 seconds.',
    )
    max_tokens = fields.Integer(
        string='Max tokens',
        default=800,
        required=True,
        help='Upper bound on the reply length. 16 to 4096.',
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        current = self.env['auction.ai.service']._settings()
        res.update({
            'enabled': current['enabled'],
            'base_url': current['base_url'],
            'api_key': current['api_key'],
            'model_name': current['model'],
            'timeout': current['timeout'],
            'max_tokens': current['max_tokens'],
        })
        return res

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._sync()
        return res

    def _sync(self):
        service = self.env['auction.ai.service']
        for record in self:
            service.save_settings(record)

    def action_test_connection(self):
        self.ensure_one()
        try:
            result = self.env['auction.ai.service'].probe()
        except UserError as err:
            message = err.args[0] if err.args else str(err)
            kind = 'danger'
        else:
            message = _('Connected. The model replied: %s') % (result.get('text') or '')
            kind = 'success'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Auction AI'),
                'message': message,
                'type': kind,
                'sticky': kind == 'danger',
            },
        }

    def action_open_requests(self):
        self.ensure_one()
        return self.env['ir.actions.act_window']._for_xml_id(
            'auction_champ_ai.action_auction_ai_request'
        )
