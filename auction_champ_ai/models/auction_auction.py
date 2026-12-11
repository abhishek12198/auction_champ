# -*- coding: utf-8 -*-
import base64
import io
import logging
import signal
import traceback
import zipfile
from datetime import datetime

from odoo import _, models
from odoo.exceptions import UserError

from ..services import squad_poster_pil
from ..services.squad_poster import jpg_filename
from ..services.squad_poster_data import build_data

_logger = logging.getLogger(__name__)


class AuctionAuction(models.Model):
    _inherit = 'auction.auction'

    def _ai_squad_poster_zip(self):
        """JPG squad posters for the selected rules, packed as one zip.

        Drawn with Pillow: no browser or Chromium is needed on the server.
        """
        if not self:
            raise UserError(_('Select at least one auction rule.'))

        # A big squad takes a few seconds per poster: disarm Odoo's per-request clocks.
        prev_alarm = None
        try:
            prev_alarm = signal.signal(signal.SIGALRM, signal.SIG_IGN)
            signal.alarm(0)
        except Exception:
            prev_alarm = None

        finder = self.env['auction.team.player']._detect_face_box
        used = set()
        rendered, failed = [], []
        try:
            for auction in self:
                label = ''
                try:
                    data = build_data(auction, finder)
                    label = data.get('team') or data.get('tournament') or 'Squad'
                    name = jpg_filename(label, used)
                    rendered.append((name, squad_poster_pil.render(data)))
                except Exception:
                    _logger.exception('Squad poster failed for auction rule %s', auction.id)
                    failed.append((label or str(auction.id), traceback.format_exc()[-600:]))
        finally:
            if prev_alarm is not None:
                try:
                    signal.signal(signal.SIGALRM, prev_alarm)
                except Exception:
                    pass

        if not rendered:
            detail = failed[0][1] if failed else ''
            raise UserError(_('The squad posters could not be rendered.\n\n%s') % detail)

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, jpg in rendered:
                archive.writestr(name, jpg)
            if failed:
                note = '%d poster(s) failed to render:\n\n%s' % (
                    len(failed), '\n\n'.join('%s\n%s' % item for item in failed))
                archive.writestr('_FAILED.txt', note.encode('utf-8'))

        tournament = self[:1].tournament_id
        label = jpg_filename(
            (tournament.name if tournament else '') or 'Squads', set(),
        ).rsplit('.', 1)[0]
        filename = 'Squad_Posters_%s_%s.zip' % (
            label, datetime.now().strftime('%Y%m%d_%H%M%S'))
        return filename, buffer.getvalue()

    def action_ai_squad_poster(self):
        """Download one JPG squad poster per selected auction rule."""
        filename, payload = self._ai_squad_poster_zip()
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(payload),
            'mimetype': 'application/zip',
            'res_model': 'auction.auction',
            'res_id': self[:1].id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }
