BG = "#FFFFFF"
CARD = "#FFFFFF"
CARD_2 = "#FFFFFF"
FIELD = "#F7F8FA"
BORDER = "#DFE4EC"
BORDER_2 = "#C5CFDC"
PRIMARY = "#202F49"
PRIMARY_LIGHT = "#304565"
PRIMARY_PRESSED = "#0D172A"
BUTTON_HOVER = "#E7EDF6"
BUTTON_PRESSED = "#BDCCE2"
BUTTON_PRESS_BORDER = "#8DA1BD"
TEXT = "#202C3E"
TEXT_SECONDARY = "#4B596D"
TEXT_MUTED = "#63738B"
DANGER = "#F07F68"
ERROR_TEXT = "#B33529"
SUCCESS = "#22C55E"
PURPLE_DARK = "#E9EDF3"
PURPLE_TEXT = PRIMARY
WHITE = "#FFFFFF"

import sys as _sys
from rvc_ui_layout_prototype.app_environment import PROFILE
APP_VERSION = "4.0"
# Product name on the program-settings info page (unchanged by the window titles below).
PRODUCT_NAME = "Blackwhale RVCv2 Client"
DEV_SUFFIX = f" [DEV v{APP_VERSION} Py{_sys.version_info.major}.{_sys.version_info.minor}]" if PROFILE.development else ""
# Shared caption version; package metadata and development identity stay separate.
WINDOW_TITLE = PRODUCT_NAME + DEV_SUFFIX
REALTIME_TITLE = FILE_TITLE = WINDOW_TITLE
class UiMetrics:
    window_preferred_width = 1020
    window_preferred_height = 720
    window_min_width = 1020
    window_min_height = 620
    max_content_width = 1000

    breakpoint_wide = 980
    breakpoint_compact = 850

    margin_outer_wide = 20
    margin_outer_compact = 20
    margin_outer_narrow = 16
    card_gap = 5
    content_bottom_gap = 30

    model_card_width_wide = 480
    side_card_width_wide = 430
    model_card_height = 320
    settings_card_height = 290

    bottom_bar_height = 70

    combo_width_wide = 320
    combo_width_compact = 280
    combo_width_narrow_max = 320

    slider_width_wide = 225
    slider_width_compact = 190
    slider_width_narrow = 160

    model_tile_width = 96
    model_tile_height = 104
    model_columns_wide = 4
    model_columns_compact = 3


WINDOW_W = UiMetrics.window_preferred_width
WINDOW_H = UiMetrics.window_preferred_height
WINDOW_MIN_W = UiMetrics.window_min_width
WINDOW_MIN_H = UiMetrics.window_min_height
CONTENT_MAX_W = UiMetrics.max_content_width
PROTOTYPE_MARK = "RVCMAX_WHITE_PROTOTYPE"

MODEL_PRESET_H = 132
CURRENT_MODEL_H = 204
MODEL_WORKSPACE_H = 278
BOTTOM_ROW_H = UiMetrics.settings_card_height

PAGE_PADDING = 24
SECTION_GAP = 12
SETTINGS_ROW_SPACING = 10
CARD_PADDING = 18
BOTTOM_CARD_GAP = 14

AUDIO_RATIO = 260
GENERAL_RATIO = 260
PERFORMANCE_RATIO = 260

FONT_FAMILY = "Pretendard JP"
# Shared Korean/English/Japanese family includes Hangul and Japanese glyphs.
FONT_FAMILY_JA = "Pretendard JP"
CONSOLE_FONT = FONT_FAMILY
