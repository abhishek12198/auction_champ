# -*- coding: utf-8 -*-
import base64
import io
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from odoo import _, models
from odoo.exceptions import UserError

from ..services.squad_poster import (
    build_poster,
    capture_height,
    chrome_binary,
    html_to_jpeg,
    jpg_filename,
    poster_font_css,
)


class AuctionAuction(models.Model):
    _inherit = 'auction.auction'

    def _ai_squad_poster_zip(self):
        """JPG squad posters for the selected rules, packed as one zip."""
        if not self:
            raise UserError(_('Select at least one auction rule.'))
        binary = chrome_binary()
        if not binary:
            raise UserError(_(
                'Chromium was not found on the server, so the squad posters '
                'could not be saved as images.'
            ))
        font_css = (
            self.env['auction.point.unit'].report_roster_display_font_css()
            + poster_font_css()
        )
        View = self.env['ir.ui.view']
        used = set()
        jobs = []
        for auction in self:
            poster = build_poster(auction)
            html = View._render_template('auction_champ_ai.ai_squad_poster_page', {
                'posters': [poster],
                'capture': True,
                'font_css': font_css,
            })
            jobs.append((
                jpg_filename(poster['team'] or poster['tournament'], used),
                str(html),
                capture_height(poster),
            ))

        workdir = tempfile.mkdtemp(prefix='asp-')
        failed = []
        rendered = []
        try:
            def _one(job):
                name, html, height = job
                try:
                    jpg = html_to_jpeg(html, height, binary, workdir)
                except Exception:
                    jpg = None
                return name, jpg

            workers = min(4, max(1, len(jobs)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_one, job): job[0] for job in jobs}
                order = {name: index for index, (name, _html, _height) in enumerate(jobs)}
                for future in as_completed(futures):
                    name, jpg = future.result()
                    rendered.append((order.get(name, 0), name, jpg))
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        rendered.sort(key=lambda item: item[0])
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for _index, name, jpg in rendered:
                if jpg:
                    archive.writestr(name, jpg)
                else:
                    failed.append(name)
            if failed:
                note = '%d poster(s) failed to render:\n\n%s' % (
                    len(failed), '\n'.join(failed))
                archive.writestr('_FAILED.txt', note.encode('utf-8'))
        if not any(jpg for _index, _name, jpg in rendered):
            raise UserError(_('The squad posters could not be rendered.'))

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
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }
