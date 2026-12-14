"""Bundled sample voice models.

A sample lives in the installation (samples/<folder>/) and is described by
samples/samples.json. The app keeps exactly one model-list entry per sample,
marked with "bundled": <sample id>. The entry is added whenever it is missing
(first run, first run after an update, a restored older backup) and is never
deleted by the user; a program setting shows or hides all samples instead.
"""
from copy import deepcopy
import json
from pathlib import Path

from model_settings import encode_settings, factory_settings

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"
MANIFEST_NAME = "samples.json"
PRESET_PREFIX = "sample-"


def _plain_name(value):
    # Only a single file/folder name: a manifest can never point outside samples/.
    return isinstance(value, str) and bool(value) and Path(value).name == value and value not in (".", "..")


def load_samples(directory=None):
    """Samples whose model file is present. A missing or broken manifest means none."""
    directory = Path(directory if directory is not None else SAMPLES_DIR)
    try:
        document = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if (not isinstance(document, dict) or document.get("version") != 1
            or not isinstance(document.get("samples"), list)):
        return []
    samples, seen = [], set()
    for item in document["samples"]:
        if not isinstance(item, dict):
            continue
        identifier, folder, model = item.get("id"), item.get("folder"), item.get("model")
        if not (_plain_name(identifier) and _plain_name(folder) and _plain_name(model)) or identifier in seen:
            continue
        base = directory / folder
        model_path = base / model
        if not model_path.is_file():
            continue  # e.g. a development checkout without the model file
        icon = item.get("icon")
        icon_path = base / icon if _plain_name(icon) and (base / icon).is_file() else None
        parameters = item.get("parameters") if isinstance(item.get("parameters"), dict) else {}
        name = item.get("name") if isinstance(item.get("name"), str) and item.get("name") else identifier
        previous = [value for value in item.get("previous_names") or [] if isinstance(value, str)]
        samples.append(dict(id=identifier, name=name, previous_names=previous, model_path=str(model_path),
                            icon_path=str(icon_path) if icon_path else "", parameters=dict(parameters)))
        seen.add(identifier)
    return samples


def sample_settings(parameters):
    """Factory model settings with the sample's own parameter values applied."""
    state = factory_settings()
    for name, value in parameters.items():
        if name in state["parameters"] and type(value) in (int, float):
            state["parameters"][name] = value
    return encode_settings(state)


def is_sample(preset):
    return isinstance(preset, dict) and isinstance(preset.get("bundled"), str) and bool(preset["bundled"])


def sync_presets(presets, samples, timestamp):
    """Return (presets, changed): missing samples appended, moved sample files re-pointed.

    Existing entries keep their name, settings, hotkey and position. A path is
    only replaced when it no longer points to a file (the installation moved),
    so a user's own icon or model choice is kept.
    """
    updated = deepcopy(presets)
    changed = False
    by_sample = {}
    for preset in updated:
        if is_sample(preset):
            by_sample.setdefault(preset["bundled"], preset)
    identifiers = {preset.get("id") for preset in updated}
    for sample in samples:
        preset = by_sample.get(sample["id"])
        if preset is None:
            identifier, suffix = PRESET_PREFIX + sample["id"], 2
            while identifier in identifiers:
                identifier, suffix = "%s%s-%d" % (PRESET_PREFIX, sample["id"], suffix), suffix + 1
            identifiers.add(identifier)
            updated.append(dict(
                id=identifier, name=sample["name"], icon_path=sample["icon_path"],
                model_path=sample["model_path"], index_path="", hotkey="",
                bundled=sample["id"], settings=sample_settings(sample["parameters"]),
                created_at=timestamp, updated_at=timestamp))
            changed = True
            continue
        # A default name from an earlier release follows the new default; a user's own name is kept.
        if preset.get("name") in sample.get("previous_names", ()) and preset.get("name") != sample["name"]:
            preset["name"] = sample["name"]
            changed = True
        for key in ("model_path", "icon_path"):
            current = str(preset.get(key) or "")
            if sample[key] and current != sample[key] and not (current and Path(current).is_file()):
                preset[key] = sample[key]
                changed = True
    return updated, changed
