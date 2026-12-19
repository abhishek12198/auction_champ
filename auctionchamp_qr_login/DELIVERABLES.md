# AuctionChamp QR Login — Deliverables

## 1. Installable addon

`auctionchamp_qr_login/` — Odoo 15 module, depends on `auction_module` + `auction_champ_website`.

## 2. Created files

| Path | Role |
|------|------|
| `__manifest__.py` / `__init__.py` | Module entry |
| `models/qr_login.py` | QR session model + state machine |
| `models/qr_redis.py` | Redis helpers (fail-open) |
| `models/user_device.py` | Device registry + revocation |
| `models/res_users.py` | Handoff `_check_credentials` + session nonce |
| `models/ir_http.py` | Track devices after password login |
| `controllers/main.py` | QR + security HTTP/JSON routes |
| `security/*` | ACL + record rules |
| `data/ir_cron.xml` | Hourly cleanup |
| `data/ir_config_parameter.xml` | TTL / retention |
| `views/qr_login_templates.xml` | Login tabs + confirm UI |
| `views/qr_device_templates.xml` | Scan + devices pages |
| `views/res_users_views.xml` | Preferences Security links |
| `static/src/js/*` | Login poller, scanner, devices |
| `static/src/css/qr_login.css` | Brand-aligned UI |
| `static/src/lib/*` | Vendored qrcode + html5-qrcode |
| `tests/test_qr_login.py` | Automated coverage |
| `README.md` | Install / security / API docs |

## 3. Modified files

None outside `auctionchamp_qr_login` (login UI is inherited via XML, not by editing `auction_champ_website`).

## 4. Models

See README § Models.

## 5. API

See README § API.

## 6. Security implementation

- SHA-256 hashed QR + handoff secrets; raw values not stored long-term
- Requestor binding (HMAC of session sid)
- Single-use QR token + single-use handoff via atomic `FOR UPDATE`
- 90s QR TTL; 60s post-approve handoff window
- CSRF on approve/reject form posts
- Rate limits (Redis + PG fallback)
- Session establishment only via `session.authenticate`
- Device revoke deletes filesystem session when possible; logout-all bumps `qr_session_nonce`

## 7. Installation

```bash
./odoo-bin -c /opt/odoo/odoo15/odoo.conf -d YOUR_DB -i auctionchamp_qr_login --stop-after-init
```

## 8. Testing

```bash
./odoo-bin -c /opt/odoo/odoo15/odoo.conf -d YOUR_DB -u auctionchamp_qr_login --test-enable --stop-after-init
```

Manual: two browsers — create QR on desktop, scan/approve on mobile session, confirm desktop lands on `/web`.

## 9. Extra dependencies

Vendored JS only. Optional Redis via existing `auction.redis.*` parameters.

## 10. Rollback

Uninstall `auctionchamp_qr_login`. Password login remains intact.
