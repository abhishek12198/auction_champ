# -*- coding: utf-8 -*-
import threading
from io import BytesIO

from PIL import Image, ImageDraw

from odoo.tests.common import BaseCase, tagged

from odoo.addons.auction_module.services import icon_player_poster as legacy
from odoo.addons.auction_module.services import icon_poster_pil


def _png(size, color, mode='RGB'):
    buffer = BytesIO()
    Image.new(mode, size, color).save(buffer, 'PNG')
    return buffer.getvalue()


def _player_png():
    im = Image.new('RGBA', (600, 800), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.ellipse((210, 80, 390, 300), fill=(150, 110, 90, 255))
    draw.rectangle((120, 290, 480, 800), fill=(40, 40, 40, 255))
    buffer = BytesIO()
    im.save(buffer, 'PNG')
    return buffer.getvalue()


@tagged('post_install', '-at_install')
class TestReservedPoster(BaseCase):

    def _render(self, **extra):
        spec = {
            'tournament_name': 'Kakkodi Cricket League',
            'season_line': 'Season 8',
            'dates_line': 'MAR 19 – MAR 21, 2027',
            'venue_line': 'KCL Ground, Kakkodi',
            'badge_label': 'Icon Player',
            'player_name': 'Roshid',
            'player_photo': _player_png(),
            'team_name': 'Yuvasakthi',
            'team_logo': _png((200, 200), (255, 255, 255)),
            'tier_color': '#e74c3c',
        }
        spec.update(extra)
        image = Image.open(BytesIO(icon_poster_pil.render(spec)))
        self.assertEqual(image.size, (1080, 1920))
        return image.convert('RGB')

    def test_banner_follows_tier_colour(self):
        # A spot on the name banner, clear of the text.
        red = self._render(tier_color='#e74c3c').getpixel((260, 1260))
        green = self._render(tier_color='#27ae60').getpixel((260, 1260))
        default = self._render(tier_color='').getpixel((260, 1260))
        self.assertGreater(red[0], red[1] + 40)
        self.assertGreater(green[1], green[0] + 40)
        self.assertGreater(default[2], default[0] + 40)

    def test_face_is_centred_at_any_photo_size(self):
        # A red "face" on a green background, well off centre in each photo.
        for size, box in (((900, 1125), (80, 90, 90, 110)),     # far shot, near a corner
                          ((1600, 900), (1200, 300, 200, 260)),  # landscape, to the right
                          ((300, 300), (90, 60, 120, 150)),      # small close-up
                          ((3000, 4000), (1300, 1900, 260, 320))):  # large, low face
            photo = Image.new('RGB', size, (30, 140, 90))
            x, y, w, h = box
            ImageDraw.Draw(photo).rectangle((x, y, x + w, y + h), fill=(220, 20, 20))
            buffer = BytesIO()
            photo.save(buffer, 'PNG')
            image = self._render(player_photo=buffer.getvalue(), face_finder=lambda im: box)
            red, green, _blue = image.getpixel(icon_poster_pil.FACE_C)
            self.assertTrue(red > 180 and green < 70, '%s: face not in the middle' % (size,))

    def test_photo_background_is_kept(self):
        image = self._render(player_photo=_png((600, 800), (30, 140, 90)),
                             face_finder=lambda im: (240, 200, 120, 150))
        red, green, blue = image.getpixel((330, 600))
        self.assertTrue(green > 110 and red < 70 and blue < 130)

    def test_missing_team_logos_and_details(self):
        self._render(team_name='', team_logo=None, tournament_logo=None,
                     season_line='', dates_line='', venue_line='')

    def test_photo_without_a_person_and_long_text(self):
        self._render(
            player_photo=_png((600, 800), (30, 140, 90)),
            player_name='Muhammed Shahabas Abdul Rahman Kunnummal',
            team_name='Royal Challengers Puthiyangadi Sporting Club',
            season_line='Reuniting legends, reviving memories and friendships',
            venue_line='Thenkurissi Panchayath Community Hall Ground, Palakkad, Kerala',
        )

    def test_renders_on_a_worker_thread(self):
        # The server renders on request threads, where memory addresses are high.
        # A truncated pointer in the logo rasteriser segfaulted only there.
        legacy._BRAND_CACHE.clear()
        done = []
        thread = threading.Thread(target=lambda: done.append(self._render()))
        thread.start()
        thread.join()
        self.assertTrue(done)

    def test_unreadable_photo_raises(self):
        with self.assertRaises(ValueError):
            self._render(player_photo=b'not an image')
