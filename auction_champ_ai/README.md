# AuctionChamp AI

Shared pipe for AI features. This module does not sell players, place bids, or edit purses.

## Where to configure it

Auction Settings → Configuration → AI

The key is a server setting (`ir.config_parameter`). The request log stores the reply and a short preview of the question. It does not store the key.

The default host is Google Gemini on the free tier: `gemini-3.5-flash-lite` at `https://generativelanguage.googleapis.com/v1beta/openai`. Create a key in Google AI Studio. No credit purchase. The call is still `POST /chat/completions` with a Bearer token, and that model can read a poster image.

A saved OpenAI address (`https://api.openai.com/v1`) or an old `gpt-4o-mini` model name is switched to this free model the next time settings are read. `https://` is required. `http://` is accepted only for localhost.

Test connection calls the provider with a one-word check. It runs while Enable AI is still off. Every other use case waits until Enable AI is on.

## How a call works

```python
result = env['auction.ai.service'].run(
    'use_case_code',
    {'player_id': player.id},
    tournament,
)
# result['text']  provider reply
# result['data']  dict returned by the use case parser
# result['request_id']  auction.ai.request row
```

`run` raises `UserError` after the log row is written. A button that shows the error should catch `UserError` so the row commits with the request.

## How the next use case is added

1. Add `usecases/<code>.py` with a class whose `code` is unique, and `register()` it.
2. Import that module from `usecases/__init__.py`.
3. `build_messages` reads one tournament and returns `{role, content}` messages.
4. `parse` returns a dict. Include `text`.
5. Put a button on the existing screen. The button shows `result` and does not write auction records by itself.
6. Add a test that patches `urllib.request.urlopen` and checks the parsed dict and the log row.

The class does not call `write` on `auction.team.player`, `auction.team`, `auction.auction`, or `auction.history`.

## Rules already in the code

- One tournament per call.
- Prompt size is capped at 100,000 characters.
- Timeout is 5–60 seconds. Reply budget is 16–4,096 tokens.
- There is no public HTTP route.
- Live bid, sell, and purse updates stay on the current auction path. A use case is started from its own button.
