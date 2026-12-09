# -*- coding: utf-8 -*-
from ..services.registry import register
from ..services.usecase import AuctionAiUseCase


class PingUseCase(AuctionAiUseCase):
    """Proves the key and the endpoint. It does not read auction data."""

    code = 'ping'
    label = 'Connection test'

    def build_messages(self, env, payload, tournament):
        return [
            {
                'role': 'system',
                'content': 'Reply with the single word pong. No punctuation.',
            },
            {'role': 'user', 'content': 'ping'},
        ]

    def parse(self, text):
        return {'text': (text or '').strip()}


register(PingUseCase())
