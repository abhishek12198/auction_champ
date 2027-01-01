# -*- coding: utf-8 -*-
import logging
import re
import time

from odoo import _, api, models
from odoo.exceptions import UserError

from ..services.provider import GEMINI_BASE_URL, GEMINI_MODEL, complete, validate_base_url
from ..services.registry import get
from .. import usecases  # noqa: F401  registers the connection test

_logger = logging.getLogger(__name__)

_MODEL_RE = re.compile(r'[A-Za-z0-9._:/\-]{1,128}')
_ROLES = {'system', 'user', 'assistant'}
_MAX_PROMPT_CHARS = 100000
_PREVIEW_CHARS = 500
_RESPONSE_CHARS = 8000
_ERROR_CHARS = 1000


class AuctionAiService(models.AbstractModel):
    """One entry point for every AI use case.

    ``run(code, payload, tournament)`` checks the switch, calls the provider,
    and writes ``auction.ai.request``. The caller shows the reply. This model
    does not write players, teams, bids, or purses.
    """

    _name = 'auction.ai.service'
    _description = 'Auction AI service'

    @api.model
    def run(self, code, payload=None, tournament=None, min_timeout=None, min_max_tokens=None,
            timeout=None):
        return self._call(
            code,
            payload=payload,
            tournament=tournament,
            allow_when_off=False,
            min_timeout=min_timeout,
            min_max_tokens=min_max_tokens,
            timeout=timeout,
        )

    @api.model
    def probe(self):
        """Connection test. Runs while the feature switch is still off."""
        return self._call('ping', allow_when_off=True)

    @api.model
    def _call(self, code, payload=None, tournament=None, allow_when_off=False,
              min_timeout=None, min_max_tokens=None, timeout=None):
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise UserError(_('The AI request data has to be a set of named values.'))
        if allow_when_off and code != 'ping':
            raise UserError(_('Only the connection test can run while AI is off.'))
        usecase = get(code)
        settings = self._settings()
        if not settings['enabled'] and not allow_when_off:
            raise UserError(_(
                'Auction AI is turned off. Turn it on under Auction Settings → Configuration → AI.'
            ))
        if not settings['api_key']:
            raise UserError(_(
                'Add a free Gemini API key under Auction Settings → Configuration → AI. '
                'Create one in Google AI Studio. No credit purchase.'
            ))
        if not settings['model']:
            raise UserError(_('Enter the model name under Auction Settings → Configuration → AI.'))
        base_url = validate_base_url(settings['base_url'])
        max_tokens = settings['max_tokens']
        if timeout:
            timeout = max(1, min(int(timeout), 90))
        else:
            timeout = settings['timeout']
            if min_timeout:
                timeout = max(timeout, min(int(min_timeout), 90))
        if min_max_tokens:
            max_tokens = max(max_tokens, min(int(min_max_tokens), 4096))
        tournament = self._tournament(tournament)

        started = time.time()
        error_message = False
        text = ''
        http_status = 0
        parsed = {}
        messages = []
        try:
            messages = usecase.build_messages(self.env, payload, tournament)
            self._check_messages(messages)
            result = complete(
                base_url,
                settings['api_key'],
                settings['model'],
                messages,
                timeout,
                max_tokens,
            )
            text = self._redact(result['text'], settings['api_key'])
            http_status = result['http_status']
            parsed = usecase.parse(text)
            if not isinstance(parsed, dict):
                raise UserError(_('This AI use case returned a result that was not a record.'))
        except UserError as exc:
            error_message = self._redact(
                exc.args[0] if exc.args else str(exc),
                settings['api_key'],
            )
        except Exception:
            _logger.exception('Auction AI use case %s failed', code)
            error_message = _('Auction AI failed before a reply was returned.')

        latency_ms = int((time.time() - started) * 1000)
        log = self.env['auction.ai.request'].sudo().create({
            'use_case': code,
            'tournament_id': tournament.id or False,
            'user_id': self.env.uid,
            'provider_model': settings['model'],
            'status': 'error' if error_message else 'done',
            'http_status': http_status or 0,
            'latency_ms': latency_ms,
            'prompt_chars': self._prompt_chars(messages),
            'request_preview': self._preview(messages, settings['api_key']),
            'response_text': self._clip(text, _RESPONSE_CHARS),
            'error_message': self._clip(error_message, _ERROR_CHARS) if error_message else False,
        })
        _logger.info(
            'Auction AI %s %s in %sms',
            code,
            'error' if error_message else 'done',
            latency_ms,
        )
        if error_message:
            raise UserError(error_message)
        return {
            'text': parsed.get('text', text),
            'data': parsed,
            'request_id': log.id,
        }

    @api.model
    def _tournament(self, tournament):
        if isinstance(tournament, int):
            return self.env['auction.tournament'].browse(tournament)
        if tournament:
            return tournament
        return self.env['auction.tournament']

    @api.model
    def _settings(self):
        icp = self.env['ir.config_parameter'].sudo()

        def _get(key, default=''):
            value = icp.get_param(key)
            if value in (None, False, ''):
                return default
            return value

        enabled = str(_get('auction_champ_ai.enabled', 'False')).lower() in ('1', 'true', 'yes')
        base_url, model = self._free_model(
            icp,
            str(_get('auction_champ_ai.base_url', GEMINI_BASE_URL)).strip(),
            str(_get('auction_champ_ai.model', GEMINI_MODEL)).strip(),
        )
        return {
            'enabled': enabled,
            'base_url': base_url,
            'api_key': str(_get('auction_champ_ai.api_key', '')).strip(),
            'model': model,
            'timeout': _bounded_int(_get('auction_champ_ai.timeout', '20'), 20, 5, 60),
            'max_tokens': _bounded_int(_get('auction_champ_ai.max_tokens', '800'), 800, 16, 4096),
        }

    @api.model
    def _free_model(self, icp, base_url, model):
        """Replace the old paid OpenAI defaults with the Gemini free tier."""
        base = (base_url or '').rstrip('/')
        switched = False
        if base == 'https://api.openai.com/v1':
            base = GEMINI_BASE_URL
            switched = True
            if not model or model.startswith('gpt-'):
                model = GEMINI_MODEL
        elif model in ('gpt-4o-mini', 'gpt-4o', 'gpt-4.1', 'gpt-4.1-mini') and base in ('', GEMINI_BASE_URL):
            model = GEMINI_MODEL
            base = base or GEMINI_BASE_URL
            switched = True
        if switched:
            icp.set_param('auction_champ_ai.base_url', base)
            icp.set_param('auction_champ_ai.model', model)
        return base or GEMINI_BASE_URL, model or GEMINI_MODEL

    @api.model
    def save_settings(self, config):
        base_url = validate_base_url(config.base_url or '')
        model = (config.model_name or '').strip()
        if not _MODEL_RE.fullmatch(model):
            raise UserError(_('Enter a model name such as gemini-3.5-flash-lite, with no spaces.'))
        timeout = config.timeout if isinstance(config.timeout, int) else 0
        if timeout < 5 or timeout > 60:
            raise UserError(_('Timeout must be between 5 and 60 seconds.'))
        max_tokens = config.max_tokens if isinstance(config.max_tokens, int) else 0
        if max_tokens < 16 or max_tokens > 4096:
            raise UserError(_('Max tokens must be between 16 and 4096.'))
        api_key = (config.api_key or '').strip()
        if '\n' in api_key or '\r' in api_key:
            raise UserError(_('The API key cannot contain a line break.'))
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('auction_champ_ai.enabled', 'True' if config.enabled else 'False')
        icp.set_param('auction_champ_ai.base_url', base_url)
        icp.set_param('auction_champ_ai.api_key', api_key)
        icp.set_param('auction_champ_ai.model', model)
        icp.set_param('auction_champ_ai.timeout', str(timeout))
        icp.set_param('auction_champ_ai.max_tokens', str(max_tokens))

    @api.model
    def _check_messages(self, messages):
        if not isinstance(messages, list) or not messages:
            raise UserError(_('This AI use case did not prepare a prompt.'))
        total = 0
        has_user = False
        for message in messages:
            if not isinstance(message, dict):
                raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
            role = message.get('role')
            if role not in _ROLES:
                raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
            text, images = self._split_content(message.get('content'), strict=True)
            total += len(text)
            if role == 'user' and (text.strip() or images):
                has_user = True
        if not has_user:
            raise UserError(_('This AI use case prepared a prompt with no question.'))
        if total > _MAX_PROMPT_CHARS:
            raise UserError(_('This AI use case prepared a prompt that is too long.'))

    @api.model
    def _split_content(self, content, strict=False):
        """Return (text, image_count). Image bytes are not included in text."""
        if isinstance(content, str):
            if strict and not content.strip():
                raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
            return content, 0
        if not isinstance(content, list) or not content:
            if strict:
                raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
            return '', 0
        texts = []
        images = 0
        for part in content:
            if not isinstance(part, dict):
                if strict:
                    raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
                continue
            kind = part.get('type')
            if kind == 'text':
                text = part.get('text')
                if not isinstance(text, str) or (strict and not text.strip()):
                    if strict:
                        raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
                    continue
                texts.append(text)
            elif kind == 'image_url':
                url = (part.get('image_url') or {}).get('url') or ''
                if not isinstance(url, str) or not url.startswith('data:image/'):
                    if strict:
                        raise UserError(_('This AI use case prepared an image the provider cannot read.'))
                    continue
                if len(url) > 8000000:
                    raise UserError(_('The poster image is too large to send.'))
                images += 1
            elif strict:
                raise UserError(_('This AI use case prepared a prompt the provider cannot read.'))
        if strict and not texts:
            raise UserError(_('This AI use case prepared a prompt with no question.'))
        if strict and images > 4:
            raise UserError(_('This AI use case prepared too many images.'))
        return '\n'.join(texts), images

    @api.model
    def _prompt_chars(self, messages):
        total = 0
        for message in messages or []:
            if not isinstance(message, dict):
                continue
            text, _images = self._split_content(message.get('content'))
            total += len(text)
        return total

    @api.model
    def _preview(self, messages, api_key):
        parts = []
        for message in messages or []:
            if not isinstance(message, dict) or message.get('role') != 'user':
                continue
            text, images = self._split_content(message.get('content'))
            if text:
                parts.append(text)
            if images:
                parts.append('[poster image]' if images == 1 else '[%s images]' % images)
        return self._clip(self._redact('\n'.join(parts), api_key), _PREVIEW_CHARS)

    @api.model
    def _redact(self, text, api_key):
        if not text or not api_key:
            return text or ''
        return text.replace(api_key, '***')

    @api.model
    def _clip(self, text, limit):
        text = text or ''
        if len(text) <= limit:
            return text
        return text[:limit] + '…'


def _bounded_int(raw, default, low, high):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value < low or value > high:
        return default
    return value
