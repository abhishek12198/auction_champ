# LiveKit deployment for AuctionChamp

LiveKit runs beside Odoo, not inside the Odoo Python environment. Audio and WebRTC stay on LiveKit. Odoo only authenticates users, issues room tokens and manages meetings.

## 1. Start LiveKit and Coturn

1. Copy this directory to the media host.
2. Edit `livekit.yaml`:
   - Replace `APIauctionchamp` / `change-me-livekit-secret-change-me`.
   - Point the webhook URL at `https://<odoo-host>/ac_owner_connect/livekit/webhook`.
   - Set Coturn host, username and password to match `turnserver.conf`.
3. Edit `turnserver.conf` with a real realm and password.
4. Start the stack:

```
docker compose up -d
```

`network_mode: host` is used so ICE UDP ports are reachable. If you cannot use host networking, publish TCP 7880, TCP 7881 and UDP 50000-60000 for LiveKit, plus 3478/UDP, 5349/TCP and the relay range for Coturn.

## 2. Nginx, HTTPS and WSS

Install `nginx-livekit.conf` as a TLS server for `livekit.example.com`. Browsers must reach LiveKit as `wss://livekit.example.com`. Odoo stays on its current HTTPS site.

## 3. Odoo

In the Odoo virtual environment:

```
pip install 'livekit-api==1.2.1' 'idna==2.8'
```

Then set Settings → Owner Connect, or export:

```
LIVEKIT_URL=wss://livekit.example.com
LIVEKIT_API_URL=http://127.0.0.1:7880
LIVEKIT_API_KEY=APIauctionchamp
LIVEKIT_API_SECRET=change-me-livekit-secret-change-me
```

Use the internal API URL from the Odoo host. Do not put the API secret in Nginx, JavaScript or the owner console.

Upgrade the module after installing `livekit-api`:

```
odoo-bin -c /etc/odoo.conf -d <database> -u ac_owner_connect
```

## 4. Firewall

Open only what this layout needs:

| Port | Protocol | Purpose |
| --- | --- | --- |
| 443 | TCP | HTTPS / WSS to Nginx for LiveKit |
| 7880 | TCP | LiveKit HTTP/WS, bind to localhost if Nginx is on the same host |
| 7881 | TCP | LiveKit ICE TCP fallback |
| 50000-60000 | UDP | LiveKit WebRTC media |
| 3478 | UDP/TCP | Coturn STUN/TURN |
| 5349 | TCP | Coturn TURN over TLS |
| 49152-65535 | UDP | Coturn relay ports |

Keep Redis closed to the public internet. This compose file does not require Redis for a single LiveKit node.

## 5. Health check

```
curl -sS http://127.0.0.1:7880
```

A running LiveKit node answers on the HTTP port. After Odoo is configured, start a meeting from Player Showcase and confirm the owner Meet tab can join.

## 6. Testing checklist

1. One organiser and one owner.
2. One organiser and five owners.
3. Multiple meeting rooms at the same time.
4. Open Discussion and Controlled Discussion.
5. Raise hand, approve, reject and revoke speaking.
6. Mute one owner and Mute All.
7. Remove a participant.
8. End the meeting; owners cannot rejoin.
9. An owner from another tournament cannot open the room.
10. Refresh the owner console during a live meeting and confirm rejoin.
11. Bid from the Live tab while the meeting stays connected.
12. Repeat on Chrome, Firefox, Safari and a mobile browser.
