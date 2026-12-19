# AuctionChamp QR Login (`auctionchamp_qr_login`)

Secure QR code login and multi-device session management for Auction Champ on **Odoo 15**.

Authenticated users approve a login on another device by scanning a 90-second, single-use QR code. Password login is unchanged.

## Features

- Login page tabs: **Password** / **QR Code**
- Mobile **Scan QR to Login** (`/auction/security/scan`)
- Explicit **Approve / Reject** confirmation
- Secure handoff via `request.session.authenticate` (Odoo 15) using a one-time secret
- **Active Devices** list with revoke / logout others / logout all
- Redis used for short-lived status (optional); PostgreSQL is the source of truth
- Hourly cleanup cron for expired / old QR rows

## Dependencies

### Odoo modules

- `auction_module`
- `auction_champ_website`
- `web`, `website`, `bus`

### Python

No new required Python packages. Optional Redis uses the existing `redis` package already used by `auction_module`.

### JavaScript (vendored)

- `static/src/lib/qrcode.min.js` — QR rendering on the login page
- `static/src/lib/html5-qrcode.min.js` — camera scanner

## Installation

1. Ensure the addon path includes this repository (e.g. `/opt/odoo/odoo15/auction_champ`).
2. Update the app list and install **AuctionChamp QR Login**, or:

```bash
./odoo-bin -c /path/to/odoo.conf -d YOUR_DB -i auctionchamp_qr_login --stop-after-init
```

To upgrade after changes:

```bash
./odoo-bin -c /path/to/odoo.conf -d YOUR_DB -u auctionchamp_qr_login --stop-after-init
```

3. Restart Odoo workers.

## Configuration

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `auctionchamp_qr_login.ttl_seconds` | `90` | QR validity window |
| `auctionchamp_qr_login.retention_days` | `7` | Audit retention for completed/rejected/expired |
| `auction.redis.enabled` / `auction.redis.uri` | existing | Reused for status/handoff cache (fail-open) |

## User guide

1. On a laptop, open `/web/login` → **Login with QR Code**.
2. On a phone already signed in: **Preferences → Security → Scan QR to Login** (or `/auction/security/scan`).
3. Scan, review device details, **Approve Login**.
4. Laptop polls status and completes authentication into `/web`.

Manage sessions at `/auction/security/devices`.

## Security notes

- QR payload is a URL with a high-entropy token; only SHA-256 hashes are stored.
- Requesting browser is bound via HMAC of its session sid.
- Scanning alone never logs the laptop in; approval is required.
- Handoff secret is single-use and consumed inside `res.users._check_credentials`.
- Device UI never exposes raw `session_sid`.
- Logout all bumps `qr_session_nonce` (included in Odoo session token fields).

## API (controllers)

| Route | Auth | Purpose |
|-------|------|---------|
| `POST /auction/qr/create` | none (JSON-RPC) | Create pending QR session |
| `GET /auction/qr/status/<public_id>` | none | Poll status (bound requestor) |
| `POST /auction/qr/complete` | none (JSON-RPC) | Consume handoff → authenticate |
| `GET /auction/qr/auth/<public_id>?t=…` | user | Confirm screen |
| `POST /auction/qr/approve` / `reject` | user | Approve / reject |
| `GET /auction/security/scan` | user | Scanner page |
| `GET /auction/security/devices` | user | Device list |
| JSON device revoke / logout routes | user | Session revocation |

## Models

- `auctionchamp.qr.login` — QR auth requests / audit
- `auctionchamp.user.device` — authorized devices

## Tests

```bash
./odoo-bin -c /path/to/odoo.conf -d YOUR_DB -u auctionchamp_qr_login --test-enable --stop-after-init
```

## Rollback

1. Uninstall **AuctionChamp QR Login** from Apps, or:

```bash
./odoo-bin -c /path/to/odoo.conf -d YOUR_DB --uninstall auctionchamp_qr_login --stop-after-init
```

2. Password login continues to work without this module (after uninstall, remove QR UI inherit automatically).

## Deployment checklist

- [ ] Module installed / upgraded
- [ ] HTTPS terminated (nginx already sets `X-Forwarded-Proto`)
- [ ] Optional: Redis enabled for lower poll load
- [ ] Verify Preferences Security links and login QR tab
- [ ] Two-browser smoke test (phone approve → desktop session)
