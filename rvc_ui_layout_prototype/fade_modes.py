"""Client-only mode memories; the backend still receives the same timing pair."""
from copy import deepcopy
import math

from rvc_ui_layout_prototype.realtime_timing import (
    FADE_KEY, LOOKAHEAD_KEY, LEGACY_FADE_KEY, FADE_MIN, FADE_MAX,
    FADE_DEFAULT, LOOKAHEAD_MAX, LOOKAHEAD_DEFAULT, migrate_timing_parameters,
    split_legacy_fade,
)

COMBINED_MAX = .50
MODE_KEY = 'fade_modes'
INTEGRATED_HINT = ('実際のフェードを最大0.04秒に制限し、超えた入力値を「後の音声を参照」の時間に割り当てます。\n'
                   '他のRVCクライアントでも使用される方式で、多くのモデル推奨値はこの状態の数値です。')
SEPARATE_HINT = ('フェードの最大値を0.15秒に広げ、「後の音声を参照」の時間を独立して調整できます。\n'
                '警告：フェードを長くすると音声が重なる場合があります。\n'
                '後の音声を待つ時間は、そのまま遅延を増やします。')
INTEGRATED_FADE_TIP = ('統合フェードの入力範囲は0.01～0.50秒です。\n'
                       '実際のフェードは最大0.04秒で、超えた分を「後の音声を参照」の待機時間に割り当てます。')


def factory_fade_modes():
    return dict(integrated=True, combined=.20, separate_saved=False,
                fade=.04, lookahead=.16)


def _tick(value, low, high):
    try:
        return (type(value) in (int, float) and math.isfinite(value) and low <= value <= high
                and abs(value * 100 - round(value * 100)) <= 1e-6)
    except OverflowError:
        return False


def valid_fade_modes(value):
    return (isinstance(value, dict) and value.keys() == factory_fade_modes().keys()
            and type(value['integrated']) is bool and type(value['separate_saved']) is bool
            and _tick(value['combined'], FADE_MIN, COMBINED_MAX)
            and _tick(value['fade'], FADE_MIN, FADE_MAX)
            and _tick(value['lookahead'], 0, LOOKAHEAD_MAX))


def mode_pair(value):
    if value['integrated']:
        return split_legacy_fade(value['combined'])
    return value['fade'], value['lookahead']


def read_fade_modes(state):
    raw = state.get('parameters')
    raw = raw if isinstance(raw, dict) else {}
    parameters = migrate_timing_parameters(raw)
    fade = parameters.get(FADE_KEY, FADE_DEFAULT)
    future = parameters.get(LOOKAHEAD_KEY, LOOKAHEAD_DEFAULT)
    fade = fade if _tick(fade, FADE_MIN, FADE_MAX) else FADE_DEFAULT
    future = future if _tick(future, 0, LOOKAHEAD_MAX) else LOOKAHEAD_DEFAULT
    pair = round(fade, 2), round(future, 2)
    saved = state.get(MODE_KEY)
    if valid_fade_modes(saved):
        result = deepcopy(saved)
        if mode_pair(result) != pair:
            # Explicit timing parameters win over stale/corrupt UI metadata.
            result.update(integrated=False, separate_saved=True, fade=pair[0], lookahead=pair[1])
        elif not result['integrated']:
            result['separate_saved'] = True
        return result
    combined = round(min(COMBINED_MAX, fade + future), 2)
    representable = split_legacy_fade(combined) == pair
    return dict(integrated=representable, combined=combined,
                separate_saved=FADE_KEY in raw and LOOKAHEAD_KEY in raw and LEGACY_FADE_KEY not in raw,
                fade=pair[0], lookahead=pair[1])


def switch_fade_mode(value, integrated):
    result = deepcopy(value)
    if not integrated and not result['separate_saved']:
        result['fade'], result['lookahead'] = split_legacy_fade(result['combined'])
        result['separate_saved'] = True
    result['integrated'] = bool(integrated)
    return result
