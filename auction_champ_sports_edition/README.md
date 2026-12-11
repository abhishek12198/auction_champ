# AuctionChamp Sports Edition

Premium sports-themed Odoo 15 backend layer for AuctionChamp.

**Module technical name:** `auction_champ_sports_edition`  
**Depends on:** `auction_backend_theme`, `auction_module`

## What it adds

- Royal-blue sidebar / navbar with gold CTAs only
- Glossy sports PNG/SVG icon pack for root apps
- Command Center root menu (existing AuctionChamp roots unchanged)
- Tournament Command Center client action (light KPI RPC, 60s refresh)
- Icon refresh on existing AuctionChamp root menus (XML IDs unchanged)

## Install

1. Ensure `auction_champ_sports_edition` is on the Odoo addons path (same path as `auction_module`).
2. Restart the Odoo service if the addons path was just added.
3. Enable Developer Mode → Apps → Update Apps List.
4. Remove the Apps filter “Apps” if needed, search **AuctionChamp Sports Edition**, Install.
5. Hard-refresh the backend (`Ctrl+Shift+R` / `Cmd+Shift+R`).

### Verification checklist

- [ ] Module appears in Apps after Update Apps List
- [ ] Install completes without XML / asset errors
- [ ] Hard-refresh shows royal-blue navbar + gradient sidebar
- [ ] Sidebar keeps original roots; Command Center appears without sport-type apps
- [ ] Command Center opens and KPI cards populate (or empty-state copy)
- [ ] Quick actions open Showcase, tournaments, pool, payment, player dashboard
- [ ] Existing menus still resolve: Tournament(s), Player Dashboard, Player Showcase, Pool Generator, Auction Settings, Payment Tracker
- [ ] Existing menu XML IDs unchanged; access groups still apply
- [ ] Live Showcase / live board / projector / bid updates unaffected
- [ ] `muk_web_theme` and `code_backend_theme` remain uninstalled

Static checks completed in development: manifest/depends, XML parse, JS syntax, icon files present, addons_path includes `auction_champ`. Runtime install was not executed here (Postgres unavailable in this environment).

## Rollback

1. Apps → uninstall **AuctionChamp Sports Edition**.
2. Hard-refresh the backend.
3. Chrome returns to `auction_backend_theme`; additive menus/actions are removed.
4. Existing `auction_module` menu XML IDs remain; their icons revert when `web_icon` is restored from the original module data on next `auction_module` upgrade if needed. If icons stay on Sports Edition paths after uninstall, upgrade `auction_module` once or re-set `web_icon` from [`auction_module/views/menu.xml`](../auction_module/views/menu.xml).

This addon adds **no** new database tables or stored fields — uninstall is safe for live-auction data.

## Performance notes

- Command Center uses one `get_command_center_data` RPC on open and every 60 seconds.
- No changes to Redis polling, bus, projector HUD, or live bid controllers.
