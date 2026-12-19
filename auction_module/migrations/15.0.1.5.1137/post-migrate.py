# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Live board defaults to staying awake; drop the 1-minute Tap to wake."""
    cr.execute(
        """
        UPDATE auction_tournament
           SET live_board_screen_idle_min = 0
         WHERE live_board_screen_idle_min IS NULL
            OR live_board_screen_idle_min = 1
        """
    )
