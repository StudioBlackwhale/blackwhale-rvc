"""Client-only, versioned settings snapshots attached to model presets."""

from copy import deepcopy
import math
import os
from rvc_ui_layout_prototype.fade_modes import MODE_KEY, factory_fade_modes, read_fade_modes
from rvc_ui_layout_prototype.realtime_timing import (
    FADE_KEY, LOOKAHEAD_KEY, FADE_MIN, FADE_MAX, FADE_DEFAULT,
    LOOKAHEAD_MIN, LOOKAHEAD_MAX, LOOKAHEAD_DEFAULT, migrate_timing_parameters,
)


SETTINGS_VERSION = 2
READABLE_SETTINGS_VERSIONS = (1, SETTINGS_VERSION)

# The realtime backend never starts more harvest workers than this.
PROCESS_LIMIT = 8


def max_processes():
    """Upper bound the backend really uses: CPU count, capped at PROCESS_LIMIT."""
    return max(1, min(os.cpu_count() or 1, PROCESS_LIMIT))


# Single source for the model slider rows: (title, kind, minimum, maximum,
# step, default, suffix, decimals). Defaults, reset and the UI read these.
GENERAL_PARAMETER_ROWS = (
    ("ノイズゲート", "int", -60, 0, 1, -60, "", 0),
    ("ピッチ", "int", -24, 24, 1, 17, "", 0),
    ("音色", "float", -1.0, 1.0, 0.01, 0.5, "", 2),
    ("Index使用率", "float", 0.0, 1.0, 0.01, 0.0, "", 2),
    ("音量バランス", "float", 0.0, 1.0, 0.01, 0.95, "", 2),
    # 0 = off: the realtime path had no protection before, so saved models sound the same.
    ("子音・息の保護", "int", 0, 100, 1, 0, "", 0),
)
# Past context and inference wait keep their original saved parameter keys.
EXTRA_MIN = 0.05
CONTEXT_KEYS = ("追加推論時間", LOOKAHEAD_KEY)  # (past, future)
PERFORMANCE_PARAMETER_ROWS = (
    ("サンプリング長さ", "float", 0.1, 2.0, 0.01, 0.75, "", 2),
    ("プロセス数", "int", 1, max_processes(), 1, min(4, max_processes()), "", 0),
    (FADE_KEY, "float", FADE_MIN, FADE_MAX, 0.01, FADE_DEFAULT, "", 2),
    (LOOKAHEAD_KEY, "float", LOOKAHEAD_MIN, LOOKAHEAD_MAX, 0.01, 0.16, "", 2),
    ("追加推論時間", "float", EXTRA_MIN, 5.0, 0.01, 3.0, "", 2),
)


def factory_parameters():
    return {row[0]: row[5] for row in GENERAL_PARAMETER_ROWS + PERFORMANCE_PARAMETER_ROWS}


def factory_settings():
    """Explicit desktop defaults, independent of the last session or model."""
    return {
        "parameters": factory_parameters(),
        "algorithm": "rmvpe", "dpdfnet_enabled": True,
        "output_noise_cancel": False, "vocoder": False,
        MODE_KEY: factory_fade_modes(),
        "adaptive_f0_enabled": False, "adaptive_f0_user_profile": "",
        "adaptive_f0_target_profile": "", "adaptive_f0_center_strength": 1.0,
        "adaptive_f0_range_strength": 1.0, "adaptive_f0_residual_pitch": 0.0,
        "adaptive_f0_max_center_shift": 18.0, "adaptive_f0_max_range_warp": 4.0,
        "adaptive_f0_ramp_ms": 200.0,
    }

MODEL_SETTING_KEYS = (
    MODE_KEY,
    "parameters", "algorithm", "dpdfnet_enabled", "output_noise_cancel", "vocoder",
    "adaptive_f0_enabled", "adaptive_f0_user_profile", "adaptive_f0_target_profile",
    "adaptive_f0_center_strength", "adaptive_f0_range_strength",
    "adaptive_f0_residual_pitch", "adaptive_f0_max_center_shift",
    "adaptive_f0_max_range_warp", "adaptive_f0_ramp_ms",
)


# Slider titles are the saved keys. Renamed rows keep reading older saves.
RENAMED_PARAMETERS = {
    "声の太さ": "音色",
    "モデル音量": "音量バランス",
    "サンプリング長": "サンプリング長さ",
}


# Rows added after settings were already being saved, with the value that matches how
# older saves behaved. restore_settings uses these instead of the defaults snapshot.
ADDED_PARAMETERS = {"子音・息の保護": 0}


def migrate_parameters(parameters, *, strict=False):
    """Copy of a parameter dict with legacy row names mapped to current ones."""
    if not isinstance(parameters, dict):
        return parameters
    result = dict(parameters)
    for old, new in RENAMED_PARAMETERS.items():
        if old in result:
            value = result.pop(old)
            result.setdefault(new, value)
    return migrate_timing_parameters(result, strict=strict)


def snapshot(state):
    result = {key: deepcopy(state[key]) for key in MODEL_SETTING_KEYS if key in state}
    if "parameters" in result:
        result["parameters"] = migrate_parameters(result["parameters"])
    return result


def encode_settings(state):
    return {"version": SETTINGS_VERSION, "values": snapshot(state)}


def restore_settings(saved, defaults):
    """Ignore unsupported/corrupt fields without inheriting another model's edits."""
    result = snapshot(defaults)
    if not isinstance(saved, dict) or type(saved.get("version")) is not int:
        return result
    if saved["version"] not in READABLE_SETTINGS_VERSIONS or not isinstance(saved.get("values"), dict):
        return result
    values = dict(saved["values"])
    legacy_timing = isinstance(values.get('parameters'), dict) and 'フェードイン/アウト' in values['parameters']
    values["parameters"] = migrate_parameters(values.get("parameters"))
    for key, default in result.items():
        value = values.get(key)
        if key == MODE_KEY:
            continue  # Timing parameters must finish restoring first.
        elif key == "parameters":
            if isinstance(value, dict):
                for name in default:
                    number = value.get(name)
                    if _finite_number(number):
                        result[key][name] = number
                # Saved before realtime protection existed: keep the sound it was saved
                # with (off), not whatever the defaults snapshot happens to hold.
                for name, factory in ADDED_PARAMETERS.items():
                    if name in default and name not in value:
                        result[key][name] = factory
        elif isinstance(default, bool):
            if isinstance(value, bool):
                result[key] = value
        elif isinstance(default, str):
            if isinstance(value, str):
                if key != "algorithm" or value in {"rmvpe", "pm", "harvest", "crepe", "fcpe"}:
                    result[key] = value
        elif _finite_number(value):
            result[key] = value
    if MODE_KEY in result:
        result[MODE_KEY] = read_fade_modes(dict(parameters=result.get('parameters', {}),
                                              **{MODE_KEY: values.get(MODE_KEY)}))
        if legacy_timing and MODE_KEY not in values:
            result[MODE_KEY]['separate_saved'] = False
    return result


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False
