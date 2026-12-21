# Owner Connect

Chat stays in Odoo. Auction audio stays on your LiveKit server.

The module does not ship a media server. Point Settings → Owner Connect at a self-hosted LiveKit install, or set the environment variables below. Audio never passes through Odoo.

## LiveKit

Install the Python server SDK in the Odoo virtual environment without upgrading existing Odoo packages:

```
pip install 'livekit-api==1.2.1' 'idna==2.8'
```

Odoo mints a short-lived LiveKit token after it checks the signed-in user, tournament and meeting. The API secret never goes to the browser. Tokens are locked to one room and one participant identity.

Environment variables override the settings form:

```
LIVEKIT_URL=wss://livekit.example.com
LIVEKIT_API_URL=http://127.0.0.1:7880
LIVEKIT_API_KEY=APIauctionchamp
LIVEKIT_API_SECRET=change-me
```

`LIVEKIT_URL` is the browser WebSocket URL. `LIVEKIT_API_URL` is optional and is used by Odoo for room management.

## Meetings

The organizer creates and starts rooms from Meeting Room Control on Player Showcase (`/auction/display_auction`). Owners join from the Meet tab on the owner console. The call stays mounted when they go back to Live to bid.

Open Discussion lets authorised owners mute and unmute themselves. Controlled Discussion keeps owner microphones unpublished until the auctioneer grants speaking permission. Raise hand, mute, mute all, remove participant and mode changes are enforced on the server through LiveKit permissions.

Declare the auction complete to close chat and end live meetings. History is kept.

## Deployment

See `deploy/livekit/README.md` for Docker Compose, Coturn, Nginx, HTTPS/WSS, ports and health checks.
