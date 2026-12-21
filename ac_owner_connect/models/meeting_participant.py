# -*- coding: utf-8 -*-
from odoo import fields, models


class MeetingParticipant(models.Model):
    _name = 'ac.meeting.participant'
    _description = 'Auction meeting participant'
    _order = 'id'

    meeting_id = fields.Many2one(
        'ac.meeting.room', required=True, ondelete='cascade', index=True,
    )
    user_id = fields.Many2one(
        'res.users', required=True, ondelete='cascade', index=True,
    )
    team_id = fields.Many2one('auction.team', ondelete='set null')
    participant_identity = fields.Char(required=True, index=True, copy=False)
    participant_role = fields.Selection(
        [
            ('organizer', 'Organizer'),
            ('owner', 'Owner'),
            ('observer', 'Observer'),
        ],
        required=True, default='owner',
    )
    join_datetime = fields.Datetime()
    leave_datetime = fields.Datetime()
    connection_status = fields.Selection(
        [
            ('invited', 'Invited'),
            ('connected', 'Connected'),
            ('disconnected', 'Disconnected'),
            ('removed', 'Removed'),
        ],
        default='invited', required=True, index=True,
    )
    is_muted = fields.Boolean(default=True)
    speaking_permission = fields.Boolean(default=False)
    hand_raised = fields.Boolean(default=False)

    _sql_constraints = [
        ('meeting_user_uniq', 'unique(meeting_id, user_id)',
         'A user has one participant row per meeting.'),
        ('meeting_identity_uniq', 'unique(meeting_id, participant_identity)',
         'A LiveKit identity is unique inside a meeting.'),
    ]
