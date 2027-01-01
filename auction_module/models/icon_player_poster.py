# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Icon Player announcement posters for a tournament.
#
#  One 1080×1350 JPEG per team that has an Icon Player, packed into one ZIP.
#
##############################################################################

import base64
import logging
from io import BytesIO

from odoo import models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class AuctionTournamentIconPosters(models.Model):
    _inherit = 'auction.tournament'

    def _icon_poster_meta(self, player):
        """Category and position already stored on the player. No new fields."""
        sport = self.tournament_type or 'cricket'
        category = ''
        position = ''
        if sport == 'football' and player.dominant_position_id:
            position = player.dominant_position_id.name or ''
        elif sport == 'kabaddi':
            position = player.kabaddi_role_label() or ''
        elif sport == 'badminton':
            labels = player.badminton_card_labels()
            category = labels.get('category') or ''
            position = labels.get('style') or ''
        if not position:
            position = (player.role or '').strip()
        tier = player.tier_id
        if tier and not tier.is_an_icon_tier and (tier.name or '').strip() and not category:
            category = tier.name.strip()
        parts = []
        for part in (category, position):
            text = (part or '').strip()
            if text and text.lower() not in [item.lower() for item in parts]:
                parts.append(text)
        return '  ·  '.join(parts)

    def _reserved_poster_players(self):
        """Every player on a Reserved Tier, one poster each."""
        players = self.env['auction.team.player'].search([
            ('tournament_id', '=', self.id),
            ('tier_id.is_an_icon_tier', '=', True),
        ])
        return players.sorted(key=lambda player: (
            (self._reserved_poster_team(player).name or '\uffff').lower(),
            self._reserved_poster_team(player).id or 0,
            (player.tier_id.name or '').lower(),
            (player.sl_no or 0),
            (player.name or '').lower(),
            player.id,
        ))

    def _reserved_poster_team(self, player):
        """Team shown on the poster.

        Assignment is normally ``assigned_team_id``. A player who is only
        listed on the team's icon players still belongs to that team.
        """
        if player.assigned_team_id:
            return player.assigned_team_id
        return self.env['auction.team'].search([
            ('tournament_id', '=', self.id),
            ('key_player_ids', 'in', player.id),
        ], limit=1)

    def _reserved_poster_face(self, im):
        """(x, y, w, h) of the face the poster is framed on, or None.

        The largest face wins. A photo that is itself a designed poster can
        hold two of nearly the same size, and the higher one is the player.
        """
        from odoo.addons.auction_module.services.yunet_guard import detect_faces

        scale = min(1.0, 800.0 / float(max(im.size) or 1))
        work = im if scale >= 1 else im.resize(
            (max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        faces = detect_faces(work)
        if not faces:
            return None
        largest = max(face[2] * face[3] for face in faces)
        best = min((face for face in faces if face[2] * face[3] >= largest * 0.85),
                   key=lambda face: face[1])
        return tuple(value / scale for value in best[:4])

    def _icon_poster_palette(self, tier_color=None):
        """Poster colours.

        With no tier colour this is the Top 5 Bid Poster palette for the
        tournament theme. A tier colour becomes the primary, darkened the
        same way a Top 5 tier sheet washes the night with that colour.
        """
        paint = self._top_bid_palette()
        color = (tier_color or '').strip()
        if color:
            ink = color
            bright = self._top_bid_mix(ink, '#ffffff', 0.35)
            base = self._top_bid_mix(ink, '#000000', 0.62)
        else:
            ink = paint['ink']
            bright = paint['bright']
            base = self._top_bid_base(paint)
        return {
            'base': base,
            'panel': self._top_bid_mix(base, ink, 0.34),
            'deep': self._top_bid_mix(base, '#000000', 0.28),
            'bright': bright,
            'ink': self._top_bid_mix(base, '#000000', 0.55),
        }

    def _icon_poster_skip_text(self, code, player_name=None):
        if code == 'no_icon':
            return _('No Reserved Tier player')
        if code == 'no_photo':
            return _('No player photograph for %s') % (player_name or _('this player'))
        if code == 'bad_photo':
            return _('Player photograph could not be read')
        return _('Poster could not be rendered')

    def action_download_icon_player_posters(self):
        """Build one poster per Reserved Tier player and download a ZIP."""
        import zipfile

        from odoo.addons.auction_module.services import icon_player_poster as posters

        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')

        teams = self.team_ids.sorted(key=lambda team: ((team.name or '').lower(), team.id))
        if not teams:
            raise UserError(_(
                'Add teams to this tournament before generating Reserved Player posters.'
            ))

        players = self._reserved_poster_players()

        season_line = posters.header_copy(self.description or '')
        tournament_logo = posters.decode_stored_image(self.logo)
        # Same YuNet detection the player cards and Top 5 posters use.
        find_face = self._reserved_poster_face

        rendered = []
        skipped = []
        index = 0
        if not players:
            raise UserError(_(
                'No Reserved Tier players are configured for the selected tournament.'
            ))

        dates_line = ''
        try:
            dates = self._iter_tournament_dates()
            if dates:
                first, last = dates[0], dates[-1]
                if first == last:
                    dates_line = first.strftime('%b %d, %Y').upper()
                elif first.year == last.year:
                    dates_line = '%s – %s, %s' % (
                        first.strftime('%b %d'), last.strftime('%b %d'), last.year)
                else:
                    dates_line = '%s – %s' % (
                        first.strftime('%b %d, %Y'), last.strftime('%b %d, %Y'))
                dates_line = dates_line.upper()
        except Exception:
            dates_line = ''
        try:
            venue_line = self.env['auction.team.player']._card_tournament_venue(self) or ''
        except Exception:
            venue_line = ''

        # A large tournament takes a while to render: disarm Odoo's per-request clocks.
        import signal
        prev_handler = None
        try:
            prev_handler = signal.signal(signal.SIGALRM, signal.SIG_IGN)
            signal.alarm(0)
        except Exception:
            prev_handler = None

        for player in players:
            team = self._reserved_poster_team(player)
            who = player.name or _('Player')
            photo = posters.decode_stored_image(player.photo)
            if not photo:
                skipped.append((who, 'no_photo', who))
                continue
            index += 1
            tier = player.tier_id
            badge = (tier.name or '').strip() or 'RESERVED'
            spec = {
                'tournament_name': self.name or '',
                'season_line': season_line,
                'description': '',
                'tournament_logo': tournament_logo,
                'tournament_type': self.tournament_type or 'cricket',
                'palette': self._icon_poster_palette(tier.color),
                'player_name': player.name or '',
                'player_meta': self._icon_poster_meta(player),
                'badge_label': badge,
                'tier_color': tier.color or '',
                'dates_line': dates_line,
                'venue_line': venue_line,
                'player_photo': photo,
                'team_name': (team.name or '') if team else '',
                'team_logo': posters.decode_stored_image(team.logo) if team else None,
                'owner_name': (team.manager or '').strip() if team else '',
                'owner_photo': posters.decode_stored_image(team.owner_photo) if team else None,
                'face_finder': find_face,
            }
            try:
                jpg = posters.render_icon_player_poster(spec)
            except Exception:
                _logger.exception(
                    'Reserved Player poster failed for player %s', player.id,
                )
                skipped.append((who, 'render', who))
                index -= 1
                continue
            rendered.append((
                posters.poster_jpg_name(index, team.name if team else '', player.name),
                jpg,
            ))

        if prev_handler is not None:
            try:
                signal.signal(signal.SIGALRM, prev_handler)
            except Exception:
                pass

        if not rendered:
            detail = '\n'.join(
                '%s — %s' % (name, self._icon_poster_skip_text(code, player_name))
                for name, code, player_name in skipped
            )
            raise UserError(_(
                'No Reserved Player posters could be generated.\n\n'
                'Reserved players: %(players)s. Posters: 0. Skipped: %(skipped)s.\n%(detail)s'
            ) % {
                'players': len(players),
                'skipped': len(skipped),
                'detail': detail,
            })

        skip_lines = [
            '%s — %s' % (name, self._icon_poster_skip_text(code, player_name))
            for name, code, player_name in skipped
        ]
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for filename, jpg in rendered:
                archive.writestr(filename, jpg)
            if skip_lines:
                summary = '\n'.join([
                    'Reserved players: %d' % len(players),
                    'Posters: %d' % len(rendered),
                    'Skipped: %d' % len(skip_lines),
                    '',
                ] + skip_lines)
                archive.writestr('SUMMARY.txt', summary.encode('utf-8'))

        zipname = posters.zip_archive_name(self.name)
        attachment = self.env['ir.attachment'].sudo().create({
            'name': zipname,
            'type': 'binary',
            'datas': base64.b64encode(buffer.getvalue()),
            'mimetype': 'application/zip',
            'res_model': 'auction.tournament',
            'res_id': self.id,
        })

        message = _('Reserved Player posters generated successfully. Download your ZIP file.')
        if skip_lines:
            message = '%s\n%s\n%s' % (
                message,
                _('Players: %s. Posters: %s. Skipped: %s.') % (
                    len(players), len(rendered), len(skip_lines),
                ),
                '\n'.join(skip_lines),
            )
            if hasattr(self.env.user, 'notify_warning'):
                self.env.user.notify_warning(
                    message, title=_('Reserved Player Posters'), sticky=True,
                )
        elif hasattr(self.env.user, 'notify_success'):
            self.env.user.notify_success(message, title=_('Reserved Player Posters'))

        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }
