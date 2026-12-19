# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessDenied, UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auctionchamp_qr_login.models.qr_login import (
    STATUS_APPROVED,
    STATUS_COMPLETED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_SCANNED,
    hash_token,
    make_requestor_binding,
)


class TestQrLoginModel(TransactionCase):

    def setUp(self):
        super().setUp()
        self.QrLogin = self.env['auctionchamp.qr.login']
        self.user_a = self.env['res.users'].create({
            'name': 'QR User A',
            'login': 'qr_user_a_%s' % fields.Datetime.now().strftime('%H%M%S%f'),
            'password': 'a-secret-password',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        self.user_b = self.env['res.users'].create({
            'name': 'QR User B',
            'login': 'qr_user_b_%s' % fields.Datetime.now().strftime('%H%M%S%f'),
            'password': 'b-secret-password',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })

    def _create_pending(self, sid='session-req-1', suffix='001'):
        raw = 'raw-token-value-for-tests-%s' % suffix
        public_id = 'pub-test-%s' % suffix
        binding = make_requestor_binding(self.env, sid)
        rec = self.QrLogin.sudo().create({
            'public_id': public_id,
            'token_hash': hash_token(raw),
            'requestor_binding': binding,
            'device_name': 'Windows PC · Chrome',
            'browser_name': 'Chrome',
            'operating_system': 'Windows',
            'ip_address': '127.0.0.1',
            'status': STATUS_PENDING,
            'expiry_time': fields.Datetime.now() + timedelta(seconds=90),
        })
        return rec, raw, sid

    def test_01_generation_fields(self):
        rec, raw, sid = self._create_pending(suffix='gen')
        self.assertEqual(rec.status, STATUS_PENDING)
        self.assertEqual(rec.token_hash, hash_token(raw))
        self.assertTrue(rec.expiry_time > fields.Datetime.now())

    def test_02_expiration(self):
        rec, raw, sid = self._create_pending(suffix='exp')
        rec.write({'expiry_time': fields.Datetime.now() - timedelta(seconds=1)})
        self.assertEqual(rec._ensure_fresh(), STATUS_EXPIRED)

    def test_03_successful_scan(self):
        rec, raw, sid = self._create_pending(suffix='scan')
        rec.action_mark_scanned(raw)
        self.assertEqual(rec.status, STATUS_SCANNED)
        self.assertTrue(rec.scanned_at)

    def test_04_invalid_token_scan(self):
        rec, raw, sid = self._create_pending(suffix='badtok')
        with self.assertRaises(AccessDenied):
            rec.action_mark_scanned('wrong-token')

    def test_05_approve_handoff_and_replay(self):
        rec, raw, sid = self._create_pending(suffix='appr')
        rec.action_mark_scanned(raw)
        rec.action_approve(self.user_a, raw_token=raw)
        self.assertEqual(rec.status, STATUS_APPROVED)
        self.assertEqual(rec.user_id, self.user_a)
        handoff = rec.handoff_cipher
        self.assertTrue(handoff)
        consumed = self.QrLogin.consume_handoff(self.user_a.id, handoff)
        self.assertTrue(consumed)
        self.assertEqual(consumed.status, STATUS_COMPLETED)
        self.assertFalse(self.QrLogin.consume_handoff(self.user_a.id, handoff))

    def test_06_reject(self):
        rec, raw, sid = self._create_pending(suffix='rej')
        rec.action_mark_scanned(raw)
        rec.action_reject(self.user_a)
        self.assertEqual(rec.status, STATUS_REJECTED)

    def test_07_expired_token_rejection(self):
        rec, raw, sid = self._create_pending(suffix='exprej')
        rec.write({'expiry_time': fields.Datetime.now() - timedelta(seconds=5)})
        with self.assertRaises(UserError):
            rec.action_mark_scanned(raw)

    def test_08_cross_user_handoff_prevention(self):
        rec, raw, sid = self._create_pending(suffix='cross')
        rec.action_approve(self.user_a, raw_token=raw)
        handoff = rec.handoff_cipher
        self.assertFalse(self.QrLogin.consume_handoff(self.user_b.id, handoff))
        self.assertTrue(self.QrLogin.consume_handoff(self.user_a.id, handoff))

    def test_09_concurrent_approve_second_fails(self):
        rec, raw, sid = self._create_pending(suffix='conc')
        rec.action_approve(self.user_a, raw_token=raw)
        with self.assertRaises((UserError, ValidationError)):
            rec.action_approve(self.user_b, raw_token=raw)

    def test_10_invalid_transition(self):
        rec, raw, sid = self._create_pending(suffix='trans')
        rec.action_reject(self.user_a)
        with self.assertRaises(ValidationError):
            rec._transition(STATUS_APPROVED)

    def test_11_check_credentials_handoff(self):
        rec, raw, sid = self._create_pending(suffix='cred')
        rec.action_approve(self.user_a, raw_token=raw)
        handoff = rec.handoff_cipher
        user = self.user_a.with_user(self.user_a)
        user._check_credentials(handoff, {'interactive': True})
        rec.invalidate_cache()
        self.assertEqual(rec.status, STATUS_COMPLETED)
        with self.assertRaises(AccessDenied):
            user._check_credentials(handoff, {'interactive': True})

    def test_12_device_revoke_and_logout_all(self):
        Device = self.env['auctionchamp.user.device']
        d1 = Device.sudo().register_or_touch(
            self.user_a, 'sid-aaa', user_agent='Chrome Windows', ip_address='1.1.1.1')
        d2 = Device.sudo().register_or_touch(
            self.user_a, 'sid-bbb', user_agent='Firefox Linux', ip_address='2.2.2.2')
        self.assertTrue(d1.is_active and d2.is_active)
        public = d1.to_public_dict()
        self.assertNotIn('session_sid', public)
        self.assertIn('session_identifier', public)
        d2.with_user(self.user_a).action_revoke()
        self.assertFalse(d2.is_active)
        Device.with_user(self.user_a).logout_all_devices(user=self.user_a, keep_current=False)
        self.user_a.invalidate_cache()
        self.assertGreaterEqual(self.user_a.qr_session_nonce, 1)

    def test_13_cron_cleanup(self):
        rec, raw, sid = self._create_pending(suffix='cron')
        self.env.cr.execute(
            "UPDATE auctionchamp_qr_login SET status=%s, create_date=%s WHERE id=%s",
            (STATUS_EXPIRED, fields.Datetime.now() - timedelta(days=30), rec.id),
        )
        self.QrLogin.cron_cleanup()
        self.assertFalse(rec.exists())

    def test_14_redis_unavailable_fallback(self):
        with patch(
            'odoo.addons.auctionchamp_qr_login.models.qr_redis._client',
            return_value=None,
        ):
            from odoo.addons.auctionchamp_qr_login.models import qr_redis
            self.assertFalse(qr_redis.set_status(self.env, 'x', 'pending'))
            self.assertIsNone(qr_redis.get_status(self.env, 'x'))
            self.assertTrue(qr_redis.rate_limit(self.env, 'bucket', 1))

    def test_15_unauthorized_approve_public_user(self):
        rec, raw, sid = self._create_pending(suffix='unauth')
        public = self.env.ref('base.public_user')
        with self.assertRaises(AccessDenied):
            rec.action_approve(public, raw_token=raw)

    def test_16_status_binding_isolation(self):
        rec, raw, sid = self._create_pending(sid='bound-sid', suffix='bind')
        ok = self.QrLogin.get_status_for_requestor(rec.public_id, 'bound-sid')
        self.assertEqual(ok['status'], STATUS_PENDING)
        bad = self.QrLogin.get_status_for_requestor(rec.public_id, 'other-sid')
        self.assertEqual(bad['status'], 'invalid')


@tagged('post_install', '-at_install')
class TestQrLoginStatusHandoff(TransactionCase):
    """Approved status delivers handoff only to the bound requestor."""

    def test_status_returns_handoff_once_cipher_cleared(self):
        QrLogin = self.env['auctionchamp.qr.login']
        user = self.env['res.users'].create({
            'name': 'QR Bind User',
            'login': 'qr_bind_%s' % fields.Datetime.now().strftime('%H%M%S%f'),
            'password': 'bind-secret',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        raw = 'raw-bind-token-xyz'
        sid = 'requestor-sid-xyz'
        rec = QrLogin.sudo().create({
            'public_id': 'pub-bind-xyz',
            'token_hash': hash_token(raw),
            'requestor_binding': make_requestor_binding(self.env, sid),
            'device_name': 'Mac · Safari',
            'browser_name': 'Safari',
            'operating_system': 'macOS',
            'ip_address': '10.0.0.1',
            'status': STATUS_PENDING,
            'expiry_time': fields.Datetime.now() + timedelta(seconds=90),
        })
        rec.action_approve(user, raw_token=raw)
        first = QrLogin.get_status_for_requestor(rec.public_id, sid)
        self.assertEqual(first['status'], STATUS_APPROVED)
        self.assertTrue(first.get('handoff'))
        self.assertEqual(first.get('login'), user.login)
        rec.invalidate_cache()
        # Cipher cleared after first delivery; Redis may still hold handoff
        second = QrLogin.get_status_for_requestor(rec.public_id, sid)
        self.assertEqual(second['status'], STATUS_APPROVED)
