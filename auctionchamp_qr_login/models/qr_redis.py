# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
"""Thin Redis helpers for QR login state. Never raises; PG remains authority."""
import json
import logging
import time

_logger = logging.getLogger(__name__)

QR_TTL = 90
RATE_TTL = 60


def _client(env):
    try:
        from odoo.addons.auction_module.services import auction_redis_service as redis_svc
        return redis_svc.get_client(env, ping=False)
    except Exception:
        _logger.debug('qr redis: client unavailable', exc_info=True)
        return None


def _key(dbname, kind, suffix):
    return 'ac:%s:qr:%s:%s' % (dbname, kind, suffix)


def set_status(env, public_id, status, extra=None, ttl=QR_TTL):
    client = _client(env)
    if client is None:
        return False
    try:
        payload = {'status': status, 'ts': time.time()}
        if extra:
            payload.update(extra)
        client.setex(
            _key(env.cr.dbname, 'status', public_id),
            int(ttl),
            json.dumps(payload, separators=(',', ':')),
        )
        return True
    except Exception:
        _logger.debug('qr redis: set_status failed', exc_info=True)
        return False


def get_status(env, public_id):
    client = _client(env)
    if client is None:
        return None
    try:
        raw = client.get(_key(env.cr.dbname, 'status', public_id))
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        return json.loads(raw)
    except Exception:
        _logger.debug('qr redis: get_status failed', exc_info=True)
        return None


def set_handoff(env, public_id, handoff_secret, ttl=QR_TTL):
    client = _client(env)
    if client is None:
        return False
    try:
        client.setex(
            _key(env.cr.dbname, 'handoff', public_id),
            int(ttl),
            handoff_secret,
        )
        return True
    except Exception:
        _logger.debug('qr redis: set_handoff failed', exc_info=True)
        return False


def pop_handoff(env, public_id):
    """Read handoff without deleting (client must still POST complete)."""
    client = _client(env)
    if client is None:
        return None
    try:
        raw = client.get(_key(env.cr.dbname, 'handoff', public_id))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            return raw.decode('utf-8')
        return raw
    except Exception:
        _logger.debug('qr redis: pop_handoff failed', exc_info=True)
        return None


def clear_handoff(env, public_id):
    client = _client(env)
    if client is None:
        return False
    try:
        client.delete(_key(env.cr.dbname, 'handoff', public_id))
        return True
    except Exception:
        _logger.debug('qr redis: clear_handoff failed', exc_info=True)
        return False


def rate_limit(env, bucket, limit, window=RATE_TTL):
    """Return True if under limit; False if rate-limited. Fail-open."""
    client = _client(env)
    if client is None:
        return True
    try:
        key = _key(env.cr.dbname, 'rate', bucket)
        count = client.incr(key)
        if count == 1:
            client.expire(key, int(window))
        return int(count) <= int(limit)
    except Exception:
        _logger.debug('qr redis: rate_limit failed', exc_info=True)
        return True
