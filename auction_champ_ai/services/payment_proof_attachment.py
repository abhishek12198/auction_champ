# -*- coding: utf-8 -*-
"""Load auction.team.player payment_proof bytes from the filestore."""
import base64
import logging
import os

import odoo

_logger = logging.getLogger(__name__)


def read_payment_proof_bytes(env, player_id):
    """Return (raw_bytes, mimetype) or (None, None) when missing/unreadable."""
    if not player_id:
        return None, None
    env.cr.execute(
        """
        SELECT store_fname, db_datas, mimetype, name
          FROM ir_attachment
         WHERE res_model = 'auction.team.player'
           AND res_field = 'payment_proof'
           AND res_id = %s
         ORDER BY id DESC
         LIMIT 1
        """,
        (int(player_id),),
    )
    row = env.cr.fetchone()
    if not row:
        return None, None
    store_fname, db_datas, mimetype, name = row
    content = None
    if store_fname:
        filepath = os.path.join(
            odoo.tools.config['data_dir'], 'filestore', env.cr.dbname, store_fname,
        )
        if os.path.exists(filepath):
            try:
                with open(filepath, 'rb') as handle:
                    content = handle.read()
            except OSError:
                _logger.warning('Could not read payment proof %s', filepath, exc_info=True)
    if content is None and db_datas:
        try:
            content = base64.b64decode(db_datas)
        except Exception:
            content = None
    if not content:
        return None, None
    mime = mimetype or 'image/jpeg'
    if name and str(name).lower().endswith('.pdf') and 'pdf' not in (mime or '').lower():
        mime = 'application/pdf'
    return content, mime
