# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
#  CONFIDENTIAL & PROPRIETARY
#
#  This source code, including but not limited to its algorithms, business
#  logic, database structures, models, controllers, views, reports, templates,
#  APIs, documentation, and related materials, constitutes proprietary and
#  confidential information owned exclusively by AuctionChamp.
#
#  This software is protected by applicable copyright laws and international
#  intellectual property treaties. Unauthorized copying, reproduction,
#  modification, distribution, publication, sublicensing, reverse engineering,
#  decompilation, disassembly, disclosure, or use of this software, in whole
#  or in part, is strictly prohibited without the prior written permission of
#  AuctionChamp.
#
#  This software is licensed, not sold. Possession of the source code does not
#  grant any right to copy, modify, redistribute, or create derivative works
#  except as expressly permitted under a valid written license agreement with
#  AuctionChamp.
#
#  Any unauthorized use may result in civil and criminal penalties under
#  applicable intellectual property and copyright laws.
#
#  Company  : AuctionChamp
#  Website  : www.auctionchamp.live
#  Email    : auctionchamp.live@gmail.com
#
#  © 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################

{
    'name' : 'Auction Champ',
    'version' : '1.5.1165',
    'summary': 'Sports Auction module',
    'sequence': 10,
    'icon': '/auction_module/static/description/icon.png',
    'description': """

    """,
    'category': 'Auction/Auction',
    'website': 'xhttps://www.odoo.com/app/invoicing',
    'images': [],
    'depends': ['bus','website', 'web_notify'],
    'external_dependencies': {
        'python': ['openpyxl'],
    },
    'post_init_hook': 'post_init_hook',
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'security/record_rules.xml',
        'data/sync_user_tournaments.xml',
        'data/report_paper_format_landscape.xml',
        'data/football_data.xml',
        'data/badminton_data.xml',
        'data/point_unit_data.xml',
        'data/auction_redis_config.xml',
        'views/auction_point_unit_view.xml',
        'views/auction_location_view.xml',
        'views/point_unit_assets.xml',
        'views/auction_tournament_view.xml',
        'views/auction_player_tier_view.xml',
        'views/auction_player_attributes_view.xml',
        'views/football_snippets.xml',
        'wizard/action_sell_player_view.xml',
        'wizard/action_set_key_player_view.xml',
        'views/auction_player_modal_template.xml',
        'views/auction_team_player.xml',
        'views/auction_team_player_deleted_view.xml',
        'views/auction_team_players_template.xml',
        'views/auction_team_players_template_pistah.xml',
        'views/auction_team_players_template_blackberry.xml',
        'views/player_sequence_selector.xml',
        'views/auction_player_card_print_list.xml',
        'views/auction_player_card_print_list_butterscotch.xml',
        'views/auction_player_card_print_list_strawberry.xml',
        'views/auction_player_card_print_list_cherry.xml',
        'views/auction_player_card_print_list_pistah.xml',
        'views/auction_player_card_print_list_lemon.xml',
        'views/auction_player_card_print_list_standard.xml',
        'views/auction_player_card_print_list_blackberry.xml',
        'views/auction_player_card_print_list_blackberry_matte.xml',
        'views/auction_player_card_print_list_portrait.xml',
        'views/auction_history_view.xml',
        'views/res_users_auction_view.xml',
        'views/auction_user_template_view.xml',
        'views/auction_player_sell_modal.xml',
        'views/auction_mystery_critical_css.xml',
        'views/auction_mystery_player.xml',
        'views/auction_break_pause_control.xml',
        'views/auction_player_template_hud.xml',
        'views/auction_player_template_new.xml',
        'views/auction_player_template_butterscotch.xml',
        'views/auction_player_template_strawberry.xml',
        'views/auction_player_template_cherry.xml',
        'views/auction_player_template_pistah.xml',
        'views/auction_player_template_lemon.xml',
        'views/auction_player_template_standard.xml',
        'views/auction_player_template_blackberry.xml',
        'views/auction_player_template_football.xml',
        'views/auction_player_card_print_football.xml',
        'views/auction_remaining_players_template.xml',
        'views/auction_blank_templates.xml',
        'views/live_board_public_templates.xml',
        'views/live_board_profile_template.xml',
        'views/live_board_unlock_template.xml',
        'views/admin_registration_unlock_template.xml',
        'views/auction_resume_template.xml',
        'views/auction_thank_you_template.xml',
        'views/auction_welcome_template.xml',
        'views/auction_projector_template.xml',
        'views/auction_youtube_overlay_template.xml',
        'views/auction_showcase_loading.xml',
        'views/auction_rules_required.xml',
        'views/auction_bid_summary_unavailable.xml',
        'views/auction_squad_poster_template.xml',
        'views/top_bid_poster_template.xml',
        'views/auction_rules_poster_template.xml',
        'views/auction_show_balance_tracker.xml',
        'views/auction_show_balance_template1.xml',
        'views/auction_squad_screen.xml',
        'views/auction_show_balance_template1_pistah.xml',
        'views/auction_show_balance_template1_blackberry.xml',
        'report/auction_report_template.xml',
        'report/team_icon_player_template.xml',
        'views/auction_history_template.xml',
        'report/players_card.xml',
        'report/auction_report.xml',
        'views/auction_team_view.xml',
        'wizard/edit_player_points_view.xml',
        'wizard/action_swap_player_view.xml',
        'wizard/action_move_player_view.xml',
        'views/auction_player_card_print.xml',
        'wizard/action_view_team_details_view.xml',
        'views/auction_auction_view.xml',
        'wizard/action_start_auction_view.xml',
        'wizard/action_bring_to_auction_view.xml',
        'wizard/action_set_to_auction_view.xml',
        'wizard/action_set_to_draft_view.xml',
        'wizard/team_pool_wizard_view.xml',
        'wizard/auction_pdf_to_png_view.xml',
        'wizard/action_remove_duplicates_view.xml',
        'wizard/action_update_tier_limits_view.xml',
        'wizard/action_migrate_tier_view.xml',
        'wizard/whatsapp_share_wizard_view.xml',
        'wizard/auction_player_upload_wizard_view.xml',
        'wizard/auction_team_upload_wizard_view.xml',
        'wizard/auction_player_stage_export_wizard_view.xml',
        'wizard/expose_contact_privacy_wizard_view.xml',
        'wizard/player_restore_wizard_view.xml',
        'wizard/player_delete_wizard_view.xml',
        'wizard/auction_player_register_wizard_view.xml',
        'wizard/action_revoke_transactions_view.xml',
        'wizard/action_deactivate_tournament_view.xml',
        'wizard/action_reactivate_tournament_view.xml',
        'wizard/auction_tournament_rename_wizard_view.xml',
        'wizard/auction_player_card_wizard_view.xml',
        'wizard/auction_top_bid_poster_wizard_view.xml',
        'wizard/auction_roster_bulk_download_wizard_view.xml',
        'views/auction_status_template.xml',
        'views/page_not_found.xml',
        'views/social_preview_head.xml',
        'views/page_head_favicon.xml',
        'views/player_registration_form.xml',
        'views/tournament_registration_form.xml',
        'views/auction_dashboard_template.xml',
        'views/payment_marker_template.xml',
        'views/squad_view.xml',
        'views/menu.xml',
    ],
    'assets': {
            'web.assets_backend': [
                    '/auction_module/static/src/js/ac_lazy_lib.js',
                    '/auction_module/static/src/js/point_unit.js',
                    '/auction_module/static/src/js/ac_points_widget.js',
                    # chart.umd + html2canvas are lazy-loaded via AcLazyLib on first use
                    # (dashboard charts / snapshots) so login does not pay ~400KB up front.
                    '/auction_module/static/src/js/auction_dashboard.js',
                    '/auction_module/static/src/css/auction_dashboard.css',
                    '/auction_module/static/src/js/player_dashboard.js',
                    '/auction_module/static/src/css/player_dashboard.css',
                    '/auction_module/static/src/js/tournament_settings_user.js',
                    '/auction_module/static/src/css/tournament_settings_user.css',
                    '/auction_module/static/src/js/squad_view.js',
                    '/auction_module/static/src/css/squad_view.css',
                    '/auction_module/static/src/js/payment_marker.js',
                    '/auction_module/static/src/css/payment_marker.css',
                    '/auction_module/static/src/js/auction_history_board.js',
                    '/auction_module/static/src/css/auction_history_board.css',
                    '/auction_module/static/src/js/dropdown_fix.js',
                    '/auction_module/static/src/js/center_toast.js',
                    '/auction_module/static/src/css/wizard_style.css',
                    '/auction_module/static/src/css/remove_duplicates.css',
                    '/auction_module/static/src/js/sell_player_presets.js',
                    '/auction_module/static/src/css/set_auction_rules.css',
                    '/auction_module/static/src/css/ac_points.css',
                    '/auction_module/static/src/css/revoke_transactions.css',
                    '/auction_module/static/src/js/revoke_transactions.js',
                    '/auction_module/static/src/js/set_auction_rules.js',
                    '/auction_module/static/src/css/sticky_header.css',
                    '/auction_module/static/src/js/sold_sound.js',
                    '/auction_module/static/src/js/sold_toast.js',
                    '/auction_module/static/src/js/screenshot.js',
                    '/auction_module/static/src/js/pool_snapshot.js',
                    '/auction_module/static/src/js/fixture_dnd.js',
                    '/auction_module/static/src/js/pool_generator.js',
                    '/auction_module/static/src/css/pool_generator.css',
                    '/auction_module/static/src/js/player_categorization.js',
                    '/auction_module/static/src/css/player_categorization.css',
                    # auction_live_queue.css is intentionally excluded from backend assets
                    # because it overrides html/body height and overflow which breaks
                    # Odoo's backend layout (including the Import File feature).
                    # It is only needed for the frontend live-queue page.
                    '/auction_module/static/src/js/auction_live_queue.js',
                    '/auction_module/static/src/css/sold_toast.css',
                    '/auction_module/static/src/css/kanban.css',
                    '/auction_module/static/src/css/tournament_form.css',
                    '/auction_module/static/src/css/player_form.css',
                    '/auction_module/static/src/css/auction_status.css',
                    '/auction_module/static/src/js/auction_status.js',
                    '/auction_module/static/src/js/tournament_systray.js',
                    '/auction_module/static/src/js/systray_cleanup.js',
                    '/auction_module/static/src/css/systray_cleanup.css',
                    '/auction_module/static/src/js/user_menu_cleanup.js',
                    '/auction_module/static/src/js/selection_badge_widget.js',
                    '/auction_module/static/src/css/selection_badge.css',
                    '/auction_module/static/src/js/selection_card_widget.js',
                    '/auction_module/static/src/css/selection_card.css',
                    '/auction_module/static/src/js/swap_player_widget.js',
                    '/auction_module/static/src/css/swap_player.css',
                    '/auction_module/static/src/js/move_player_widget.js',
                    '/auction_module/static/src/css/move_player.css',
                    '/auction_module/static/src/js/date_tags_widget.js',
                    '/auction_module/static/src/css/date_tags.css',
                    '/auction_module/static/src/js/color_picker_widget.js',
                    '/auction_module/static/src/js/player_photo_crop_widget.js',
                    '/auction_module/static/src/js/player_kanban.js',
                    '/auction_module/static/src/js/player_delete_confirm.js',
                    '/auction_module/static/src/js/whatsapp_share.js',
                    '/auction_module/static/src/js/tournament_calendar.js',

                ],
            'web.assets_qweb': [
                '/auction_module/static/src/xml/tournament_systray.xml',
                '/auction_module/static/src/xml/tournament_calendar.xml',
            ],
            'web.assets_frontend': [
                '/auction_module/static/src/js/ac_lazy_lib.js',
                '/auction_module/static/src/lib/html2canvas.min.js',
                '/auction_module/static/src/js/point_unit.js',
                '/auction_module/static/src/css/auction_live_queue.css',
                '/auction_module/static/src/css/player_registration.css',
                '/auction_module/static/src/css/player_registration_pro.css',
                '/auction_module/static/src/css/tournament_registration.css',
                '/auction_module/static/src/js/auction_live_queue.js',
                '/auction_module/static/src/js/screenshot.js',
                '/auction_module/static/src/js/auction.js',
            ],
        },
    'demo': [
    ],
    'installable': True,
    'application': True,

    'license': 'Other proprietary',
}
