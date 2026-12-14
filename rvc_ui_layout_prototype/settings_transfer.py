"""Strict portable model settings, separate from permissive legacy restoration."""
from copy import deepcopy
import math
from model_settings import SETTINGS_VERSION, READABLE_SETTINGS_VERSIONS, encode_settings, factory_settings, migrate_parameters
from fade_modes import MODE_KEY, read_fade_modes, valid_fade_modes

FORMAT = "newrvc-model-settings"


def decode_transfer(document, partial=False):
    """Validate a model settings document.

    partial=True accepts files that lack some keys (for example, written before a
    setting existed). Present keys are still validated; the caller keeps its
    current value for every missing key. Unknown keys are always rejected.
    """
    invalid = "モデル設定ファイルの形式または値が正しくありません。"
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise ValueError(invalid)
    if type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError(invalid)
    saved = document.get("settings")
    if not isinstance(saved, dict) or type(saved.get("version")) is not int or saved["version"] not in READABLE_SETTINGS_VERSIONS:
        raise ValueError(invalid)
    saved = deepcopy(saved)
    values = saved.get("values")
    if isinstance(values, dict) and "parameters" in values:
        # Missing means "leave unchanged" for partial imports. An explicit
        # invalid value (including None) must still fail validation below.
        values["parameters"] = migrate_parameters(values["parameters"], strict=True)
        if not partial and isinstance(values["parameters"], dict):
            # Files written before realtime 子音・息の保護 existed had no protection.
            values["parameters"].setdefault("子音・息の保護", 0)
    defaults = factory_settings()
    if isinstance(values, dict) and not partial and MODE_KEY not in values:
        values[MODE_KEY] = read_fade_modes(values)

    def validate(value, default):
        if isinstance(default, dict):
            if not isinstance(value, dict):
                return False
            keys_ok = value.keys() <= default.keys() if partial else value.keys() == default.keys()
            return keys_ok and all(validate(value[key], default[key]) for key in value)
        if isinstance(default, bool):
            return isinstance(value, bool)
        if isinstance(default, str):
            return isinstance(value, str)
        try:
            return type(value) in (int, float) and math.isfinite(value)
        except OverflowError:
            return False

    if (not validate(values, defaults)
            or (MODE_KEY in values and not valid_fade_modes(values[MODE_KEY]))
            or values.get("algorithm", "rmvpe") not in {"rmvpe", "pm", "harvest", "crepe", "fcpe"}):
        raise ValueError(invalid)
    saved["version"] = SETTINGS_VERSION
    return deepcopy(saved)


def encode_transfer(state):
    document = {"format": FORMAT, "version": 1, "settings": encode_settings(state)}
    decode_transfer(document)
    return document
