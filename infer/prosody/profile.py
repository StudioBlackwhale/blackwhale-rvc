"""Validated profile format for Personal Pitch Range Adapter v0.1."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Optional


SCHEMA_VERSION = 1
PITCH_UNIT = "midi_note_float"
PITCH_FORMULA = "69 + 12 * log2(f0_hz / 440)"
PROFILE_TYPES = frozenset({"user", "target"})
PROFILE_STATUSES = frozenset({"preview", "formal"})
QUANTILE_NAMES = ("p01", "p05", "p10", "p25", "p50", "p75", "p90", "p95", "p99")
MAPPING_QUANTILE_NAMES = ("p05", "p10", "p25", "p50", "p75", "p90", "p95")
PREVIEW_MIN_VOICED_SECONDS = 30.0
PREVIEW_MAX_VOICED_SECONDS = 60.0
FORMAL_MIN_VOICED_SECONDS = 180.0


class ProfileValidationError(ValueError):
    """Raised when an external pitch profile is unsafe or incompatible."""


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ProfileValidationError(f"{field} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ProfileValidationError(f"{field} must be a finite number") from exc
    if not math.isfinite(number):
        raise ProfileValidationError(f"{field} must be finite")
    return number

def _integer(value: Any, field: str) -> int:
    number = _finite_number(value, field)
    if not number.is_integer():
        raise ProfileValidationError(f"{field} must be an integer")
    return int(number)




def _nonempty_text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ProfileValidationError(f"{field} must not be empty")
    return text


def sha256_file(path: Path) -> str:
    """Return a lowercase SHA-256 digest without loading the whole file."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().lower()


@dataclass(frozen=True)
class RmvpeSignature:
    name: str
    implementation: str
    checkpoint_sha256: str
    threshold: float
    sample_rate: int
    hop_length: int
    f0_min: float
    f0_max: float
    precision: str

    @staticmethod
    def from_mapping(value: Mapping[str, Any]) -> "RmvpeSignature":
        if not isinstance(value, Mapping):
            raise ProfileValidationError("extractor must be an object")
        name = _nonempty_text(value.get("name"), "extractor.name").lower()
        if name != "rmvpe":
            raise ProfileValidationError(f"unsupported extractor: {name}")
        checkpoint = _nonempty_text(
            value.get("checkpoint_sha256"), "extractor.checkpoint_sha256"
        ).lower()
        if len(checkpoint) != 64 or any(ch not in "0123456789abcdef" for ch in checkpoint):
            raise ProfileValidationError("extractor.checkpoint_sha256 must be a SHA-256 digest")
        threshold = _finite_number(value.get("threshold"), "extractor.threshold")
        sample_rate = _integer(value.get("sample_rate"), "extractor.sample_rate")
        hop_length = _integer(value.get("hop_length"), "extractor.hop_length")
        f0_min = _finite_number(value.get("f0_min"), "extractor.f0_min")
        f0_max = _finite_number(value.get("f0_max"), "extractor.f0_max")
        precision = _nonempty_text(value.get("precision"), "extractor.precision").lower()
        if threshold <= 0 or threshold >= 1:
            raise ProfileValidationError("extractor.threshold must be between 0 and 1")
        if sample_rate <= 0 or hop_length <= 0:
            raise ProfileValidationError("extractor sample_rate and hop_length must be positive")
        if not 0 < f0_min < f0_max:
            raise ProfileValidationError("extractor f0_min must be below f0_max")
        if precision not in {"float16", "float32"}:
            raise ProfileValidationError("extractor.precision must be float16 or float32")
        return RmvpeSignature(
            name=name,
            implementation=_nonempty_text(
                value.get("implementation"), "extractor.implementation"
            ),
            checkpoint_sha256=checkpoint,
            threshold=threshold,
            sample_rate=sample_rate,
            hop_length=hop_length,
            f0_min=f0_min,
            f0_max=f0_max,
            precision=precision,
        )

    def compatibility_key(self) -> tuple:
        return (
            self.name,
            self.implementation,
            self.checkpoint_sha256,
            self.threshold,
            self.sample_rate,
            self.hop_length,
            self.f0_min,
            self.f0_max,
            self.precision,
        )


@dataclass(frozen=True)
class TargetBinding:
    model_id: str
    model_sha256: str
    profile_revision: str

    @staticmethod
    def from_mapping(value: Mapping[str, Any]) -> "TargetBinding":
        if not isinstance(value, Mapping):
            raise ProfileValidationError("target_binding must be an object")
        model_sha = _nonempty_text(value.get("model_sha256"), "target_binding.model_sha256").lower()
        if len(model_sha) != 64 or any(ch not in "0123456789abcdef" for ch in model_sha):
            raise ProfileValidationError("target_binding.model_sha256 must be a SHA-256 digest")
        return TargetBinding(
            model_id=_nonempty_text(value.get("model_id"), "target_binding.model_id"),
            model_sha256=model_sha,
            profile_revision=_nonempty_text(
                value.get("profile_revision"), "target_binding.profile_revision"
            ),
        )


@dataclass(frozen=True)
class F0Profile:
    schema_version: int
    profile_type: str
    status: str
    pitch_unit: str
    pitch_formula: str
    extractor: RmvpeSignature
    voiced_frames: int
    voiced_seconds: float
    quantiles: tuple[float, ...]
    target_binding: Optional[TargetBinding] = None
    source_summary: Optional[Mapping[str, Any]] = None

    @staticmethod
    def from_mapping(value: Mapping[str, Any]) -> "F0Profile":
        if not isinstance(value, Mapping):
            raise ProfileValidationError("profile root must be an object")
        schema_version = _integer(value.get("schema_version"), "schema_version")
        if schema_version != SCHEMA_VERSION:
            raise ProfileValidationError(f"unsupported schema_version: {schema_version}")
        profile_type = _nonempty_text(value.get("profile_type"), "profile_type").lower()
        if profile_type not in PROFILE_TYPES:
            raise ProfileValidationError(f"unsupported profile_type: {profile_type}")
        status = _nonempty_text(value.get("status"), "status").lower()
        if status not in PROFILE_STATUSES:
            raise ProfileValidationError(f"unsupported profile status: {status}")
        pitch_unit = _nonempty_text(value.get("pitch_unit"), "pitch_unit")
        pitch_formula = _nonempty_text(value.get("pitch_formula"), "pitch_formula")
        if pitch_unit != PITCH_UNIT or pitch_formula != PITCH_FORMULA:
            raise ProfileValidationError(
                f"profile pitch representation must be {PITCH_UNIT!r} / {PITCH_FORMULA!r}"
            )
        voiced_frames = _integer(value.get("voiced_frames"), "voiced_frames")
        voiced_seconds = _finite_number(value.get("voiced_seconds"), "voiced_seconds")
        if voiced_frames <= 0 or voiced_seconds <= 0:
            raise ProfileValidationError("voiced frame count and duration must be positive")
        if status == "preview" and not (
            PREVIEW_MIN_VOICED_SECONDS <= voiced_seconds <= PREVIEW_MAX_VOICED_SECONDS
        ):
            raise ProfileValidationError(
                "preview profiles require 30 to 60 seconds of voiced audio"
            )
        if status == "formal" and voiced_seconds < FORMAL_MIN_VOICED_SECONDS:
            raise ProfileValidationError(
                "formal profiles require at least 180 seconds of voiced audio"
            )
        quantile_data = value.get("f0")
        if not isinstance(quantile_data, Mapping):
            raise ProfileValidationError("f0 must be an object of MIDI-note quantiles")
        quantiles = tuple(
            _finite_number(quantile_data.get(name), f"f0.{name}") for name in QUANTILE_NAMES
        )
        if any(left >= right for left, right in zip(quantiles, quantiles[1:])):
            raise ProfileValidationError("F0 quantiles must be strictly increasing")
        extractor = RmvpeSignature.from_mapping(value.get("extractor"))
        expected_seconds = voiced_frames * extractor.hop_length / float(extractor.sample_rate)
        tolerance = max(0.05, 2.0 * extractor.hop_length / extractor.sample_rate)
        if abs(expected_seconds - voiced_seconds) > tolerance:
            raise ProfileValidationError(
                "voiced_seconds is inconsistent with voiced_frames and extractor hop"
            )
        target_data = value.get("target_binding")
        target_binding = TargetBinding.from_mapping(target_data) if target_data is not None else None
        if profile_type == "target" and target_binding is None:
            raise ProfileValidationError("target profiles require target_binding")
        return F0Profile(
            schema_version=schema_version,
            profile_type=profile_type,
            status=status,
            pitch_unit=pitch_unit,
            pitch_formula=pitch_formula,
            extractor=extractor,
            voiced_frames=voiced_frames,
            voiced_seconds=voiced_seconds,
            quantiles=quantiles,
            target_binding=target_binding,
            source_summary=value.get("source_summary")
            if isinstance(value.get("source_summary"), Mapping)
            else None,
        )

    def quantile(self, name: str) -> float:
        try:
            return self.quantiles[QUANTILE_NAMES.index(name)]
        except ValueError as exc:
            raise KeyError(name) from exc

    def mapping_quantiles(self) -> tuple[float, ...]:
        return tuple(self.quantile(name) for name in MAPPING_QUANTILE_NAMES)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema_version": self.schema_version,
            "profile_type": self.profile_type,
            "status": self.status,
            "pitch_unit": self.pitch_unit,
            "pitch_formula": self.pitch_formula,
            "extractor": asdict(self.extractor),
            "voiced_frames": self.voiced_frames,
            "voiced_seconds": self.voiced_seconds,
            "f0": dict(zip(QUANTILE_NAMES, self.quantiles)),
        }
        if self.target_binding is not None:
            result["target_binding"] = asdict(self.target_binding)
        if self.source_summary is not None:
            result["source_summary"] = dict(self.source_summary)
        return result


def load_f0_profile(
    path: Path,
    expected_type: Optional[str] = None,
) -> F0Profile:
    """Load and validate an external profile with path-rich failures."""

    profile_path = Path(path)
    try:
        text = profile_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileValidationError(f"cannot read profile {profile_path}: {exc}") from exc
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProfileValidationError(f"invalid JSON in profile {profile_path}: {exc}") from exc
    try:
        profile = F0Profile.from_mapping(value)
    except ProfileValidationError as exc:
        raise ProfileValidationError(f"invalid profile {profile_path}: {exc}") from exc
    if expected_type is not None and profile.profile_type != expected_type:
        raise ProfileValidationError(
            f"profile {profile_path} has type {profile.profile_type}, expected {expected_type}"
        )
    return profile


def save_f0_profile(path: Path, profile: F0Profile) -> None:
    """Atomically write a validated UTF-8 profile."""

    validated = F0Profile.from_mapping(profile.to_dict())
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    try:
        temporary.write_text(
            json.dumps(validated.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def validate_profile_pair(
    user_profile: F0Profile,
    target_profile: F0Profile,
    runtime_extractor: RmvpeSignature,
    target_model_id: str,
    target_model_sha256: str,
) -> None:
    """Reject profile pairs that do not match each other and the live model."""

    if user_profile.profile_type != "user" or target_profile.profile_type != "target":
        raise ProfileValidationError("profile pair must contain user then target profiles")
    user_key = user_profile.extractor.compatibility_key()
    target_key = target_profile.extractor.compatibility_key()
    runtime_key = runtime_extractor.compatibility_key()
    if user_key != target_key:
        raise ProfileValidationError("user and target RMVPE configurations do not match")
    if user_key != runtime_key:
        raise ProfileValidationError("profiles do not match the active realtime RMVPE configuration")
    binding = target_profile.target_binding
    if binding is None:
        raise ProfileValidationError("target profile has no model binding")
    if binding.model_id != target_model_id:
        raise ProfileValidationError(
            f"target profile model_id {binding.model_id!r} does not match {target_model_id!r}"
        )
    if binding.model_sha256.lower() != target_model_sha256.lower():
        raise ProfileValidationError("target profile model fingerprint does not match the RVC model")
