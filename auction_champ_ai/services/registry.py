# -*- coding: utf-8 -*-
import logging

from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)
_USECASES = {}


def register(usecase):
    """Register a use case. A later import of the same code replaces the old one.

    Odoo reloads addon modules when the registry is rebuilt. Replacement keeps
    that reload from crashing. Two different classes should not share a code.
    """
    code = (getattr(usecase, 'code', '') or '').strip()
    if not code:
        raise ValueError('An AI use case needs a code.')
    current = _USECASES.get(code)
    if current is not None and type(current) is not type(usecase):
        _logger.warning(
            'Replacing AI use case %s (%s) with %s',
            code, type(current).__name__, type(usecase).__name__,
        )
    _USECASES[code] = usecase
    return usecase


def unregister(code):
    _USECASES.pop(code, None)


def get(code):
    usecase = _USECASES.get(code)
    if usecase is None:
        raise UserError(_('Unknown AI use case: %s') % (code or ''))
    return usecase
