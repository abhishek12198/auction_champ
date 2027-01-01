# -*- coding: utf-8 -*-
"""OpenAI-compatible chat call. Stdlib only, so the module installs with Odoo."""
import json
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from odoo import _
from odoo.exceptions import UserError

_LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1')
_COMPLETIONS = '/chat/completions'

# Google AI Studio free tier. Reads text and images. No credit purchase.
GEMINI_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai'
GEMINI_MODEL = 'gemini-3.5-flash-lite'
_GEMINI_HOST = 'generativelanguage.googleapis.com'


def validate_base_url(url):
    """https endpoint, or http only when the host is this machine."""
    raw = (url or '').strip()
    if not raw or len(raw) > 300:
        raise UserError(_('Enter an AI base URL that starts with https://.'))
    parsed = urlsplit(raw)
    host = (parsed.hostname or '').lower()
    if parsed.username or parsed.password:
        raise UserError(_('Put the API key in the key field, not in the URL.'))
    if parsed.fragment:
        raise UserError(_('The AI base URL cannot include a # fragment.'))
    local = host in _LOCAL_HOSTS
    if not host or parsed.scheme not in ('https', 'http'):
        raise UserError(_('Enter an AI base URL that starts with https://.'))
    if parsed.scheme == 'http' and not local:
        raise UserError(_(
            'http:// is allowed only for localhost. Use https:// for any other host.'
        ))
    base = raw.rstrip('/')
    if base.endswith(_COMPLETIONS):
        base = base[:-len(_COMPLETIONS)]
    return base


def complete(base_url, api_key, model, messages, timeout, max_tokens):
    """POST /chat/completions and return {'text', 'http_status'}."""
    url = validate_base_url(base_url) + _COMPLETIONS
    body = json.dumps(_request_body(url, model, messages, max_tokens)).encode('utf-8')
    request = urllib.request.Request(url, data=body, method='POST')
    request.add_header('Content-Type', 'application/json')
    request.add_header('Authorization', 'Bearer %s' % api_key)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = getattr(response, 'status', 200)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')[:500]
        detail = _redact(detail, api_key)
        raise UserError(_('The AI provider returned HTTP %s. %s') % (exc.code, detail))
    except (urllib.error.URLError, socket.timeout) as exc:
        reason = getattr(exc, 'reason', exc)
        raise UserError(_('The AI provider could not be reached. %s') % reason)
    try:
        payload = json.loads(raw.decode('utf-8'))
    except ValueError:
        raise UserError(_('The AI provider returned a response that was not JSON.'))
    text = _message_text(payload)
    if not text:
        raise UserError(_('The AI provider returned an empty reply.'))
    return {'text': text, 'http_status': status}


def _request_body(url, model, messages, max_tokens):
    """Gemini's free tier spends output tokens on thinking, so keep that low.

    Other hosts keep a fixed temperature and no Gemini-only field.
    """
    host = (urlsplit(url).hostname or '').lower()
    body = {
        'model': model,
        'messages': messages,
        'max_tokens': max_tokens,
    }
    if host == _GEMINI_HOST:
        # Flash-Lite defaults to minimal thinking. `low` adds latency.
        body['reasoning_effort'] = 'minimal'
    else:
        body['temperature'] = 0.2
    return body


def _message_text(payload):
    choices = payload.get('choices') if isinstance(payload, dict) else None
    if not choices:
        return ''
    message = (choices[0] or {}).get('message') or {}
    content = message.get('content')
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(part.get('text') or '')
        content = ''.join(parts)
    if not isinstance(content, str):
        return ''
    return content.strip()


def _redact(text, api_key):
    if not text or not api_key:
        return text or ''
    return text.replace(api_key, '***')
