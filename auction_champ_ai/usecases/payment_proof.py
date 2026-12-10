# -*- coding: utf-8 -*-
import json
import re

from odoo import _
from odoo.exceptions import UserError

from ..services.registry import register
from ..services.usecase import AuctionAiUseCase

_PROMPT = """You check one image from an Indian sports-auction player registration form.
Decide whether it is payment proof.

Reply with JSON only. No markdown.

{"valid": true, "reason": "short reason"}

Mark valid true when the image is likely a payment proof screenshot, even if cropped, slightly blurry, or partially cut off.
Accept common Indian payment apps and banks: GPay, PhonePe, Paytm, BHIM, Amazon Pay, WhatsApp Pay, Cred, bank UPI apps, NEFT/IMPS/RTGS receipts, and card/net-banking success screens.
Useful signs (any strong subset is enough): Paid/Successful/Completed, amount (₹/Rs/INR), UPI ID, UTR/transaction/reference id, payee/merchant name, date/time, or payment-app chrome.

Mark valid false only when it is clearly not payment proof: selfie, player photo, ID card, jersey photo, logo, meme, blank image, wallpaper, or a QR code alone with no payment confirmation.

If unsure between a payment receipt and something else, prefer valid true.
reason must be one short sentence.
"""


class PaymentProofUseCase(AuctionAiUseCase):
    code = 'payment_proof'
    label = 'Payment proof'

    def build_messages(self, env, payload, tournament):
        image = (payload or {}).get('image_base64') or ''
        if image.startswith('data:'):
            data_url = image
        else:
            data_url = 'data:image/jpeg;base64,' + image
        if not image:
            raise UserError(_('Upload a payment screenshot.'))
        return [
            {'role': 'system', 'content': _PROMPT},
            {
                'role': 'user',
                'content': [
                    {
                        'type': 'text',
                        'text': 'Is this a valid payment proof screenshot?',
                    },
                    {'type': 'image_url', 'image_url': {'url': data_url}},
                ],
            },
        ]

    def parse(self, text):
        data = _load_json(text)
        valid = data.get('valid')
        if isinstance(valid, str):
            valid = valid.strip().lower() in ('1', 'true', 'yes', 'y')
        else:
            valid = bool(valid)
        reason = _clean(data.get('reason'), 160)
        if not reason:
            reason = (
                'Payment screenshot looks valid.'
                if valid else
                'This does not look like a payment proof screenshot.'
            )
        return {
            'text': text,
            'valid': valid,
            'reason': reason,
        }


def _load_json(text):
    raw = (text or '').strip()
    raw = re.sub(r'^```(?:json)?\s*', '', raw)
    raw = re.sub(r'\s*```$', '', raw)
    try:
        data = json.loads(raw)
    except ValueError:
        start = raw.find('{')
        end = raw.rfind('}')
        if start < 0 or end <= start:
            raise UserError(_('This payment screenshot could not be checked.'))
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError:
            raise UserError(_('This payment screenshot could not be checked.'))
    if not isinstance(data, dict):
        raise UserError(_('This payment screenshot could not be checked.'))
    return data


def _clean(value, limit):
    text = ' '.join(str(value or '').split())
    if not text or text.lower() in ('null', 'none', 'n/a', '-'):
        return ''
    return text[:limit]


register(PaymentProofUseCase())
