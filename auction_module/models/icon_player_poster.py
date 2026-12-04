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

    def _icon_poster_player(self, team, assigned_icons):
        """Primary Icon Player for this team.

        ``key_player_ids`` is the team's Icon Player list. A player flagged
        ``icon_player`` and assigned to the team counts as well. One poster
        is produced per team, using the first Icon Player on that list.
        """
        linked = team.key_player_ids.filtered('icon_player')
        ordered = []
        seen = set()
        for player in linked:
            if player.id in seen:
                continue
            ordered.append(player)
            seen.add(player.id)
        extras = assigned_icons.filtered(
            lambda player: player.assigned_team_id.id == team.id and player.id not in seen
        ).sorted(key=lambda player: ((player.sl_no or 0), player.id))
        ordered.extend(extras)
        return ordered[0] if ordered else self.env['auction.team.player']

    def _icon_poster_palette(self):
        """Theme colours for the poster, taken from the Top 5 Bid Poster palette.

        Both posters read as one set because they derive base, panel, and deep
        from the same ``_top_bid_palette`` for this tournament's theme.
        """
        paint = self._top_bid_palette()
        base = self._top_bid_base(paint)
        return {
            'base': base,
            'panel': self._top_bid_mix(base, paint['ink'], 0.34),
            'deep': self._top_bid_mix(base, '#000000', 0.28),
            'bright': paint['bright'],
            'ink': self._top_bid_mix(base, '#000000', 0.55),
        }

    def _icon_poster_skip_text(self, code, player_name=None):
        if code == 'no_icon':
            return _('No Icon Player assigned')
        if code == 'no_photo':
            return _('No player photograph for %s') % (player_name or _('this player'))
        if code == 'bad_photo':
            return _('Player photograph could not be read')
        return _('Poster could not be rendered')

    def action_download_icon_player_posters(self):
        """Build one Icon Player poster per eligible team and download a ZIP."""
        import zipfile

        from odoo.addons.auction_module.services import icon_player_poster as posters

        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')

        teams = self.team_ids.sorted(key=lambda team: ((team.name or '').lower(), team.id))
        if not teams:
            raise UserError(_(
                'Add teams to this tournament before generating Icon Player posters.'
            ))

        assigned_icons = self.env['auction.team.player'].search([
            ('tournament_id', '=', self.id),
            ('icon_player', '=', True),
            ('assigned_team_id', 'in', teams.ids),
        ])
        # Prefetch the Icon Player lists in one query.
        teams.mapped('key_player_ids')

        season_line = posters.header_copy(self.description or '')
        palette = self._icon_poster_palette()
        tournament_logo = posters.decode_stored_image(self.logo)
        # Same YuNet detection the player cards and Top 5 posters use.
        find_face = self.env['auction.team.player']._detect_face_box

        rendered = []
        skipped = []
        index = 0
        for team in teams:
            player = self._icon_poster_player(team, assigned_icons)
            if not player:
                skipped.append((team.name or _('Team'), 'no_icon', ''))
                continue
            photo = posters.decode_stored_image(player.photo)
            if not photo:
                skipped.append((team.name or _('Team'), 'no_photo', player.name or ''))
                continue
            index += 1
            badge = (player.squad_poster_icon_label or '').strip() or 'ICON PLAYER'
            spec = {
                'tournament_name': self.name or '',
                'season_line': season_line,
                'description': '',
                'tournament_logo': tournament_logo,
                'palette': palette,
                'player_name': player.name or '',
                'player_meta': self._icon_poster_meta(player),
                'badge_label': badge,
                'player_photo': photo,
                'team_name': team.name or '',
                'team_logo': posters.decode_stored_image(team.logo),
                'owner_name': (team.manager or '').strip(),
                'owner_photo': posters.decode_stored_image(team.owner_photo),
                'face_finder': find_face,
            }
            try:
                jpg = posters.render_icon_player_poster(spec)
            except Exception:
                _logger.exception(
                    'Icon Player poster failed for team %s player %s', team.id, player.id,
                )
                skipped.append((team.name or _('Team'), 'render', player.name or ''))
                index -= 1
                continue
            rendered.append((posters.poster_jpg_name(index, team.name), jpg))

        if not rendered:
            if skipped and all(code == 'no_icon' for _name, code, _player in skipped):
                raise UserError(_(
                    'No Icon Players are configured for the selected tournament.'
                ))
            detail = '\n'.join(
                '%s — %s' % (name, self._icon_poster_skip_text(code, player_name))
                for name, code, player_name in skipped
            )
            raise UserError(_(
                'No Icon Player posters could be generated.\n\n'
                'Teams: %(teams)s. Posters: 0. Skipped: %(skipped)s.\n%(detail)s'
            ) % {
                'teams': len(teams),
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
                    'Teams: %d' % len(teams),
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

        message = _('Icon Player posters generated successfully. Download your ZIP file.')
        if skip_lines:
            message = '%s\n%s\n%s' % (
                message,
                _('Teams: %s. Posters: %s. Skipped: %s.') % (
                    len(teams), len(rendered), len(skip_lines),
                ),
                '\n'.join(skip_lines),
            )
            if hasattr(self.env.user, 'notify_warning'):
                self.env.user.notify_warning(
                    message, title=_('Icon Player Posters'), sticky=True,
                )
        elif hasattr(self.env.user, 'notify_success'):
            self.env.user.notify_success(message, title=_('Icon Player Posters'))

        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }
