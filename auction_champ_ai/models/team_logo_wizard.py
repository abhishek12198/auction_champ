# -*- coding: utf-8 -*-
import base64

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.poster_image import prepare_model_image

_MAX_LOGOS = 24
_MAX_LOGO_BYTES = 8 * 1024 * 1024


class AuctionAiTeamLogoWizard(models.TransientModel):
    _name = 'auction.ai.team.logo.wizard'
    _description = 'Create teams from logos'

    tournament_id = fields.Many2one(
        'auction.tournament',
        string='Tournament',
        required=True,
    )
    logo_ids = fields.Many2many(
        'ir.attachment',
        'auction_ai_team_logo_attachment_rel',
        'wizard_id',
        'attachment_id',
        string='Team logos',
    )

    def action_submit(self):
        self.ensure_one()
        if not self.env.user.has_group('auction_module.group_auction_group'):
            raise AccessError(_('Only an auction user can create teams from logos.'))
        if not self.tournament_id:
            raise UserError(_('Open this from a tournament.'))
        logos = self.logo_ids
        if not logos:
            raise UserError(_('Select one or more team logos.'))
        if len(logos) > _MAX_LOGOS:
            raise UserError(_('Select at most %s logos at once.') % _MAX_LOGOS)

        created = []
        failed = []
        used = {
            (team.name or '').strip().lower()
            for team in self.tournament_id.team_ids
        }
        for logo in logos:
            label = logo.name or _('logo')
            try:
                name = self._name_from_logo(logo)
            except (UserError, ValueError, OSError) as exc:
                failed.append('%s: %s' % (label, exc.args[0] if exc.args else exc))
                continue
            if not name:
                failed.append(_('%s: no team name was readable on the logo.') % label)
                continue
            name = self._unique_name(name, used)
            self.env['auction.team'].create({
                'name': name,
                'manager': '%s-Owner' % name,
                'logo': logo.datas,
                'tournament_id': self.tournament_id.id,
            })
            created.append(name)

        if not created:
            detail = '\n'.join(failed) if failed else _('No team logos were read.')
            raise UserError(detail)
        message = _('%s team(s) created: %s.') % (len(created), ', '.join(created))
        if failed:
            message = '%s\n%s' % (message, '\n'.join(failed))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Add Team AI'),
                'message': message,
                'type': 'success' if not failed else 'warning',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _name_from_logo(self, logo):
        raw = base64.b64decode(logo.datas or b'')
        if not raw:
            raise UserError(_('The file is empty.'))
        if len(raw) > _MAX_LOGO_BYTES:
            raise UserError(_('The logo is larger than 8 MB.'))
        mimetype = (logo.mimetype or '').lower()
        if mimetype and not mimetype.startswith('image/'):
            raise UserError(_('Use an image file.'))
        model_image = prepare_model_image(raw)
        result = self.env['auction.ai.service'].run(
            'team_logo',
            {'image_base64': base64.b64encode(model_image).decode('ascii')},
            tournament=self.tournament_id,
            min_timeout=45,
            min_max_tokens=200,
        )
        return ((result.get('data') or {}).get('name') or '').strip()

    @staticmethod
    def _unique_name(name, used):
        candidate = name
        number = 2
        while candidate.lower() in used:
            candidate = '%s %s' % (name, number)
            number += 1
        used.add(candidate.lower())
        return candidate
