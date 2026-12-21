# -*- coding: utf-8 -*-
from odoo import fields, models


class MeetingActivity(models.Model):
    _name = 'ac.meeting.activity'
    _description = 'Auction meeting activity'
    _order = 'id desc'

    meeting_id = fields.Many2one(
        'ac.meeting.room', required=True, ondelete='cascade', index=True,
    )
    participant_id = fields.Many2one(
        'ac.meeting.participant', ondelete='set null', index=True,
    )
    activity_type = fields.Selection(
        [
            ('created', 'Meeting created'),
            ('started', 'Meeting started'),
            ('joined', 'Participant joined'),
            ('left', 'Participant left'),
            ('hand_raised', 'Hand raised'),
            ('hand_lowered', 'Hand lowered'),
            ('speak_granted', 'Speaking permission granted'),
            ('speak_revoked', 'Speaking permission revoked'),
            ('hand_rejected', 'Speak request rejected'),
            ('muted', 'Participant muted'),
            ('mute_all', 'Room muted'),
            ('removed', 'Participant removed'),
            ('mode', 'Meeting mode changed'),
            ('ended', 'Meeting ended'),
            ('deleted', 'Meeting deleted'),
        ],
        required=True, index=True,
    )
    description = fields.Char()
    activity_datetime = fields.Datetime(required=True, default=fields.Datetime.now)
