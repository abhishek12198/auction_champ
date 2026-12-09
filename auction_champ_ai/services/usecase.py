# -*- coding: utf-8 -*-
"""Contract for one AI feature.

A use case reads auction data and returns text. It does not sell a player,
place a bid, or write a purse. The screen that calls it shows the reply and
leaves the existing buttons in charge of any change.
"""


class AuctionAiUseCase(object):
    code = ''
    label = ''

    def build_messages(self, env, payload, tournament):
        """Return OpenAI-style messages: a list of {role, content}."""
        raise NotImplementedError

    def parse(self, text):
        """Turn the provider reply into a dict. `text` is always included."""
        return {'text': text}
