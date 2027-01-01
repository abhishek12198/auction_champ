# -*- coding: utf-8 -*-
"""Squad poster in the franchise layout.

Photos are cropped toward the face. Colours come from the tournament theme.
The poster does not sell a player, place a bid, or change a purse.
"""
import base64
import logging
import os
import shutil
import subprocess
import uuid
from io import BytesIO

from PIL import Image, ImageOps

_logger = logging.getLogger(__name__)

# Pixels below the sheet are this colour so the JPG can be cropped to the poster.
PAD = (255, 0, 255)
WIDTH = 1080


def poster_bytes(value):
    if not value:
        return b''
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(('Kb', 'Mb', 'Gb', 'bytes')):
            return b''
        try:
            return base64.b64decode(text)
        except Exception:
            return b''
    if not isinstance(value, bytes):
        return b''
    if value.startswith(b'\x89PNG') or value.startswith(b'\xff\xd8') or value.startswith(b'GIF'):
        return value
    try:
        decoded = base64.b64decode(value, validate=False)
    except Exception:
        return b''
    return decoded if decoded else b''


def face_crop_uri(value, width, height, quality=86):
    """Portrait crop, centred across and held high so the face stays in frame."""
    raw = poster_bytes(value)
    if not raw or width < 1 or height < 1:
        return ''
    try:
        image = Image.open(BytesIO(raw))
        image = ImageOps.exif_transpose(image)
        image = image.convert('RGB')
    except Exception:
        return ''
    src_w, src_h = image.size
    if src_w < 1 or src_h < 1:
        return ''
    target = float(width) / float(height)
    src_ratio = float(src_w) / float(src_h)
    if src_ratio > target:
        crop_h = src_h
        crop_w = max(1, int(round(src_h * target)))
        left = max(0, (src_w - crop_w) // 2)
        top = 0
    else:
        crop_w = src_w
        crop_h = max(1, int(round(src_w / target)))
        left = 0
        top = int(round((src_h - crop_h) * 0.08))
        top = max(0, min(top, src_h - crop_h))
    cropped = image.crop((left, top, left + crop_w, top + crop_h))
    cropped = cropped.resize((width, height), Image.LANCZOS)
    output = BytesIO()
    cropped.save(output, format='JPEG', quality=quality, optimize=True)
    return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


def watermark_uri(sport, ink):
    """Faint game mark for the poster background. Transparent PNG, tinted to the theme."""
    name = {
        'cricket': 'cricket',
        'football': 'football',
        'kabaddi': 'kabaddi',
        'kabbadi': 'kabaddi',
        'badminton': 'badminton',
    }.get((sport or 'cricket').lower(), 'cricket')
    path = os.path.normpath(os.path.join(
        os.path.dirname(__file__), '..', '..', 'auction_module',
        'static', 'src', 'assets', 'images', 'sport_silhouettes', name + '.png',
    ))
    try:
        image = Image.open(path).convert('RGBA')
    except Exception:
        return ''
    red, green, blue = _hex_rgb(ink, (16, 88, 176))
    alpha = image.getchannel('A').point(lambda level: min(255, int(level * 1.7)))
    tinted = Image.new('RGBA', image.size, (red, green, blue, 0))
    tinted.putalpha(alpha)
    output = BytesIO()
    tinted.save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


def _hex_rgb(value, fallback):
    text = (value or '').strip().lstrip('#')
    if len(text) == 3:
        text = ''.join(ch * 2 for ch in text)
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return fallback


def poster_font_css():
    """Heavy sports faces for the title, the team name, and the owner line."""
    from markupsafe import Markup
    font_dir = os.path.normpath(os.path.join(
        os.path.dirname(__file__), '..', '..', 'auction_module',
        'static', 'src', 'assets', 'fonts',
    ))
    faces = (
        ('Rush Driver', 'RushDriver-Italic.otf', 'opentype', '400'),
        ('Anton', 'Anton-Regular.ttf', 'truetype', '400'),
        ('Oswald', 'Oswald-Bold.ttf', 'truetype', '700'),
    )
    chunks = []
    for family, filename, fmt, weight in faces:
        path = os.path.join(font_dir, filename)
        try:
            with open(path, 'rb') as handle:
                raw = base64.b64encode(handle.read()).decode('ascii')
        except Exception:
            continue
        mime = 'font/otf' if fmt == 'opentype' else 'font/ttf'
        chunks.append(
            "@font-face{font-family:'%s';src:url(data:%s;base64,%s) format('%s');"
            "font-weight:%s;font-style:normal;}"
            % (family, mime, raw, fmt, weight)
        )
    return Markup(''.join(chunks))


def _display_size(text, steps):
    length = len(text or '')
    for limit, size in steps:
        if length <= limit:
            return size
    return steps[-1][1]


def stadium_uri():
    """Cinematic stadium panorama for the header floodlights."""
    if stadium_uri.cached is not None:
        return stadium_uri.cached
    path = os.path.normpath(os.path.join(
        os.path.dirname(__file__), '..', '..', 'auction_module',
        'static', 'img', 'squad_poster_stadium.jpg',
    ))
    try:
        image = Image.open(path).convert('RGB')
    except Exception:
        stadium_uri.cached = ''
        return ''
    image.thumbnail((1080, 400), Image.LANCZOS)
    output = BytesIO()
    image.save(output, format='JPEG', quality=88, optimize=True)
    stadium_uri.cached = 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    return stadium_uri.cached


stadium_uri.cached = None


def _brand_logo_uri():
    path = os.path.normpath(os.path.join(
        os.path.dirname(__file__), '..', '..', 'auction_module',
        'static', 'src', 'assets', 'images', 'logo.svg',
    ))
    try:
        with open(path, 'rb') as handle:
            raw = handle.read()
    except Exception:
        return ''
    if not raw:
        return ''
    return 'data:image/svg+xml;base64,' + base64.b64encode(raw).decode('ascii')


def logo_uri(value):
    raw = poster_bytes(value)
    if not raw:
        return ''
    try:
        image = Image.open(BytesIO(raw))
        image = ImageOps.exif_transpose(image)
        if image.mode not in ('RGB', 'RGBA'):
            image = image.convert('RGBA')
        output = BytesIO()
        image.save(output, format='PNG')
        return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    except Exception:
        return ''


def role_line(role):
    text = (role or '').strip()
    low = text.lower()
    if any(word in low for word in ('wicket', 'keeper', 'wk')):
        return 'WICKET KEEPER', 'wk'
    if 'all' in low and 'round' in low:
        return 'ALL-ROUNDER', 'all'
    if any(word in low for word in ('bowl', 'spin', 'pace', 'fast', 'medium')):
        return 'BOWLER', 'bowl'
    if any(word in low for word in ('bat', 'open', 'middle', 'finish')):
        return 'BATTER', 'bat'
    return (text or 'PLAYER').upper()[:28], 'bat'


def _clean_label(text):
    cleaned = (text or '').strip()
    if cleaned.lower() in ('', 'player', 'role', 'n/a', 'na', '-', '—'):
        return ''
    return cleaned


def _selection_label(player, field_name):
    raw = player[field_name]
    if not raw:
        return ''
    labels = dict(player._fields[field_name].selection or [])
    return _clean_label(labels.get(raw, ''))


def display_role(player, sport):
    """Line under the name. Cricket keeps the role. Other games use their own field."""
    sport = (sport or 'cricket').lower()
    if sport == 'football':
        position = player.dominant_position_id
        label = _clean_label(position.name) if position else ''
        label = label or _clean_label(player.role)
        return (label or 'PLAYER').upper()[:28], 'pos'
    if sport == 'kabaddi':
        label = _selection_label(player, 'kabaddi_role') or _clean_label(player.role)
        if label.lower().replace(' ', '') == 'allrounder':
            label = 'All Rounder'
        return (label or 'PLAYER').upper()[:28], 'pos'
    if sport == 'badminton':
        label = _selection_label(player, 'badminton_category') or _clean_label(player.role)
        return (label or 'PLAYER').upper()[:28], 'pos'
    return role_line(player.role)


def _mix(env, a, b, amount):
    return env['auction.tournament']._top_bid_mix(a, b, amount)


def _player_card(player, icon, sport):
    label, kind = display_role(player, sport)
    photo = player.with_context(bin_size=False).photo
    size = (440, 400) if icon else (280, 320)
    return {
        'name': (player.name or '').upper(),
        'role': label,
        'kind': kind,
        'icon': icon,
        'photo': face_crop_uri(photo, size[0], size[1]),
    }


def build_poster(auction):
    """One franchise poster for an auction-rules record."""
    auction = auction.with_context(bin_size=False)
    team = auction.team_id
    tournament = auction.tournament_id
    env = auction.env
    paint = tournament._top_bid_palette() if tournament else {}
    ink = paint.get('ink') or '#1058B0'
    bright = paint.get('bright') or '#F5A623'
    theme_key = paint.get('key') or ''
    if theme_key == 'vanilla':
        # The display ink for vanilla is a taupe. The poster uses the theme primary.
        ink = '#5B7EB8'
    elif theme_key == 'cherry':
        # Cherry must read dark red on black. Strawberry keeps the light pink look.
        ink = '#9A0F22'
        bright = '#DC143C'
    dates = tournament.format_tournament_dates('%d %b %Y', ' - ') if tournament else ''
    venue = ''
    if tournament:
        venue = (tournament.auction_venue or '').strip() or tournament.get_venue_label()
    icon_ids = set(team.key_player_ids.ids) if team else set()
    points_by_id = {}
    for line in auction.player_ids:
        player = line.player_id
        if not player:
            continue
        points_by_id[player.id] = max(points_by_id.get(player.id, 0), line.points or 0)
    seen = set()
    icon_players = []
    regular_players = []
    candidates = list(team.key_player_ids) if team else []
    candidates.extend(line.player_id for line in auction.player_ids if line.player_id)
    for player in candidates:
        if player.id in seen:
            continue
        seen.add(player.id)
        reserved = bool(player.icon_player) or player.id in icon_ids or bool(
            player.tier_id and player.tier_id.is_an_icon_tier)
        if reserved:
            icon_players.append(player)
        else:
            regular_players.append(player)
    icon_players = _by_points(icon_players, points_by_id)
    regular_players = _by_points(regular_players, points_by_id)
    sport = (tournament.tournament_type or 'cricket') if tournament else 'cricket'
    icons = [_player_card(player, True, sport) for player in icon_players]
    regulars = [_player_card(player, False, sport) for player in regular_players]
    owner_photo = team.with_context(bin_size=False).owner_photo if team else False
    hero = ''
    if tournament:
        hero = env['auction.point.unit'].report_sport_silhouette(sport, ink, '#FFFFFF') or ''
    icon_layout = 'row'
    if len(icons) == 1:
        icon_layout = 'one'
    elif len(icons) == 2:
        icon_layout = 'two'
    sponsors = _sponsor_cards(tournament)
    sponsor_cols, sponsor_height = _sponsor_frame(len(sponsors))
    return {
        'tournament': (tournament.name or '').upper() if tournament else '',
        'title_size': _display_size(
            (tournament.name or '') if tournament else '',
            ((16, 52), (24, 44), (32, 36), (99, 30)),
        ),
        'blurb': ((tournament.description or '').strip() if tournament else ''),
        'dates': dates,
        'venue': venue,
        'team': (team.name or '').upper() if team else '',
        'team_size': _display_size(
            (team.name or '') if team else '',
            ((8, 78), (12, 66), (18, 52), (99, 40)),
        ),
        'owner': (team.manager or '').upper() if team else '',
        'owner_photo': face_crop_uri(owner_photo, 280, 280),
        'team_logo': logo_uri(team.logo) if team else '',
        'tournament_logo': logo_uri(tournament.logo) if tournament else '',
        'hero': hero,
        'stadium': stadium_uri(),
        'watermark': watermark_uri(sport, ink),
        'brand_logo': _brand_logo_uri(),
        'icon_layout': icon_layout,
        'count': len(icons) + len(regulars),
        'icons': icons,
        'rows': _regular_rows(regulars),
        'sponsors': sponsors,
        'sponsor_style': '--sponsor-cols:%d;--sponsor-h:%dpx;' % (
            sponsor_cols, sponsor_height,
        ),
        'ink': ink,
        'bright': bright,
        'night': (
            '#120305' if theme_key == 'cherry'
            else _mix(env, ink, '#04101f', 0.42)
        ),
        # Body type on the sheet. Cherry is dark, so the type stays light.
        'tone': '#F8E8EC' if theme_key == 'cherry' else _mix(env, ink, '#04101f', 0.42),
        'wash': (
            _mix(env, ink, '#1A0508', 0.35) if theme_key == 'cherry'
            else _mix(env, ink, '#ffffff', 0.72)
        ),
        'paper': (
            _mix(env, ink, '#0A0204', 0.22) if theme_key == 'cherry'
            else _mix(env, ink, '#ffffff', 0.84)
        ),
        'card': (
            _mix(env, ink, '#2A0A10', 0.45) if theme_key == 'cherry'
            else _mix(env, ink, '#ffffff', 0.22)
        ),
        'card_deep': (
            _mix(env, ink, '#000000', 0.55) if theme_key == 'cherry'
            else _mix(env, ink, '#000000', 0.38)
        ),
        'gold': bright,
    }


def chrome_binary():
    """Prefer the real Chromium binary over the Snap wrapper (/snap/bin/...)."""
    candidates = (
        '/snap/chromium/current/usr/lib/chromium-browser/chrome',
        '/usr/lib/chromium-browser/chrome',
        '/usr/lib/chromium/chromium',
        '/opt/google/chrome/chrome',
        '/usr/bin/google-chrome',
        '/usr/bin/google-chrome-stable',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser',
    )
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    for name in ('google-chrome-stable', 'google-chrome', 'chromium', 'chromium-browser'):
        found = shutil.which(name)
        if not found:
            continue
        # Snap's /snap/bin/chromium is a wrapper; follow to the real binary when possible.
        if found.startswith('/snap/bin/') and os.path.isfile(
                '/snap/chromium/current/usr/lib/chromium-browser/chrome'):
            return '/snap/chromium/current/usr/lib/chromium-browser/chrome'
        if os.access(found, os.X_OK):
            return found
    return None


def _by_points(players, points_by_id):
    """MVP first: highest sold price, then the rest in decreasing order."""
    return sorted(
        players,
        key=lambda player: (
            -(points_by_id.get(player.id, 0) or 0),
            (player.name or '').lower(),
        ),
    )


def _regular_rows(players):
    """Highest players fill the shorter top row. Fuller rows follow underneath."""
    if not players:
        return []
    remainder = len(players) % 6
    if remainder:
        parts = [players[:remainder]]
        rest = players[remainder:]
        parts.extend(rest[i:i + 6] for i in range(0, len(rest), 6))
    else:
        parts = [players[i:i + 6] for i in range(0, len(players), 6)]
    rows = []
    for part in parts:
        count = len(part)
        if count == 6:
            layout, style = 'six', ''
        elif count == 2:
            layout, style = 'ends', ''
        elif count == 1:
            layout, style = 'one', ''
        else:
            layout, style = 'fit', '--cols:%d;' % count
        rows.append({'layout': layout, 'cards': part, 'style': style})
    return rows


def _sponsor_cards(tournament):
    """Tournament sponsor logos, in the order set on the tournament."""
    cards = []
    if not tournament:
        return cards
    for sponsor in tournament.advertiser_ids:
        image = sponsor.with_context(bin_size=False).image
        logo = logo_uri(image)
        if not logo:
            continue
        cards.append({
            'name': sponsor.name or 'Sponsor',
            'logo': logo,
        })
        if len(cards) >= 10:
            break
    return cards


def _sponsor_frame(count):
    """How many logos share a row, and how tall each plate is."""
    if count <= 1:
        return 1, 112
    if count == 2:
        return 2, 96
    if count == 3:
        return 3, 88
    if count == 4:
        return 4, 80
    if count <= 6:
        return count, 72
    return 5, 68


def capture_height(poster):
    """Tall enough for the squad, then the magenta pad is cropped away."""
    icons = len(poster.get('icons') or [])
    rows = poster.get('rows') or []
    icon_rows = ((icons + 2) // 3) if icons else 0
    height = 520 + icon_rows * 360 + len(rows) * 250
    for row in rows:
        count = len(row.get('cards') or [])
        if count and count < 6:
            height += int(180 * (6 - count) / 3.0)
    sponsor_count = len(poster.get('sponsors') or [])
    if sponsor_count:
        cols, plate = _sponsor_frame(sponsor_count)
        sponsor_rows = (sponsor_count + cols - 1) // cols
        height += 48 + sponsor_rows * (plate + 12)
    return min(9000, max(1100, height))


def _row_is_pad(pixels, y, width):
    hits = 0
    seen = 0
    for x in range(0, width, 4):
        seen += 1
        red, green, blue = pixels[x, y]
        if abs(red - PAD[0]) < 18 and green < 24 and abs(blue - PAD[2]) < 18:
            hits += 1
    return seen and (hits / float(seen)) > 0.97


def crop_poster_jpeg(raw):
    image = Image.open(BytesIO(raw)).convert('RGB')
    width, height = image.size
    pixels = image.load()
    bottom = height - 1
    while bottom > 40 and _row_is_pad(pixels, bottom, width):
        bottom -= 1
    image = image.crop((0, 0, width, min(height, bottom + 2)))
    output = BytesIO()
    image.save(output, format='JPEG', quality=92, optimize=True, dpi=(72, 72))
    return output.getvalue()


def _chrome_preexec():
    """Lift Odoo's soft memory / CPU caps so Chromium can start.

    Odoo sets RLIMIT_AS soft to ``limit_memory_hard`` (~2.5 GiB). Modern
    Chromium maps more than that and dies with SIGTRAP if the soft cap stays.
    The hard limit is usually unlimited, so the child can raise soft to hard.
    """
    import resource
    try:
        _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, (hard, hard))
    except Exception:
        pass
    try:
        _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
        resource.setrlimit(resource.RLIMIT_CPU, (hard, hard))
    except Exception:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except Exception:
        pass


def _chrome_command(binary, html_path, png_path, height, profile_dir, headless_flag):
    return [
        binary,
        headless_flag,
        '--disable-gpu',
        '--no-sandbox',
        '--disable-dev-shm-usage',
        '--disable-software-rasterizer',
        '--disable-extensions',
        '--disable-background-networking',
        '--disable-default-apps',
        '--disable-sync',
        '--disable-translate',
        '--metrics-recording-only',
        '--mute-audio',
        '--no-first-run',
        '--safebrowsing-disable-auto-update',
        '--force-device-scale-factor=1',
        '--hide-scrollbars',
        '--allow-file-access-from-files',
        '--user-data-dir=' + profile_dir,
        '--window-size=%d,%d' % (WIDTH, int(height)),
        '--screenshot=' + png_path,
        'file://' + html_path,
    ]


def html_to_jpeg(html, height, binary, workdir):
    """Screenshot the poster HTML with headless Chromium. Return JPEG bytes or None."""
    folder = os.path.join(workdir, uuid.uuid4().hex)
    os.makedirs(folder)
    html_path = os.path.join(folder, 'poster.html')
    png_path = os.path.join(folder, 'poster.png')
    with open(html_path, 'w', encoding='utf-8') as handle:
        handle.write(html)

    # Prefer the new headless mode on Chromium 112+; fall back to classic.
    last_err = b''
    for headless_flag in ('--headless=new', '--headless'):
        if os.path.isfile(png_path):
            try:
                os.remove(png_path)
            except Exception:
                pass
        profile = os.path.join(folder, 'profile-' + headless_flag.replace('=', ''))
        command = _chrome_command(
            binary, html_path, png_path, height, profile, headless_flag)
        env = os.environ.copy()
        # Snap Chromium is happier with a writable HOME / XDG under our workdir.
        env.setdefault('HOME', folder)
        env['XDG_CONFIG_HOME'] = os.path.join(folder, 'xdg-config')
        env['XDG_CACHE_HOME'] = os.path.join(folder, 'xdg-cache')
        env['XDG_DATA_HOME'] = os.path.join(folder, 'xdg-data')
        for path in (env['XDG_CONFIG_HOME'], env['XDG_CACHE_HOME'], env['XDG_DATA_HOME']):
            os.makedirs(path, exist_ok=True)
        try:
            proc = subprocess.run(
                command, timeout=90, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=True, preexec_fn=_chrome_preexec, env=env)
        except subprocess.TimeoutExpired:
            _logger.warning('Squad poster screenshot timed out (%s)', headless_flag)
            last_err = b'timeout'
            continue
        if os.path.isfile(png_path) and os.path.getsize(png_path) > 1000:
            with open(png_path, 'rb') as handle:
                return crop_poster_jpeg(handle.read())
        last_err = (getattr(proc, 'stderr', b'') or b'')[-600:]
        _logger.warning(
            'Squad poster screenshot failed (%s) rc=%s %s',
            headless_flag,
            getattr(proc, 'returncode', None),
            last_err,
        )
    html_to_jpeg.last_error = last_err.decode('utf-8', 'replace') if last_err else 'no image'
    return None


html_to_jpeg.last_error = ''

def jpg_filename(label, used):
    import re
    part = re.sub(r'[^A-Za-z0-9]+', '_', label or 'Squad').strip('_') or 'Squad'
    part = part[:50]
    name = part + '.jpg'
    number = 2
    while name.lower() in used:
        name = '%s_%s.jpg' % (part, number)
        number += 1
    used.add(name.lower())
    return name
