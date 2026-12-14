"""Build a validated Personal Pitch Range Adapter profile with RMVPE."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody.profile import (  # noqa: E402
    F0Profile,
    PITCH_FORMULA,
    PITCH_UNIT,
    QUANTILE_NAMES,
    RmvpeSignature,
    TargetBinding,
    save_f0_profile,
    sha256_file,
)


AUDIO_EXTENSIONS = frozenset(
    {".wav", ".flac", ".ogg", ".aif", ".aiff", ".mp3", ".m4a", ".wma"}
)
RMVPE_IMPLEMENTATION = "newrvcv2.infer.lib.rmvpe.RMVPE"
SAMPLE_RATE = 16000
HOP_LENGTH = 160
F0_MIN = 50.0
F0_MAX = 1100.0
DEFAULT_THRESHOLD = 0.03
DEFAULT_CHUNK_SECONDS = 30.0


@dataclass(frozen=True)
class AudioRecord:
    path: Path
    samples: np.ndarray
    duration_seconds: float
    decoder: str


@dataclass(frozen=True)
class FilteredF0:
    values_hz: np.ndarray
    invalid_frames: int
    out_of_range_frames: int
    octave_error_frames: int


def discover_audio_files(source: Path) -> list[Path]:
    source = Path(source)
    if source.is_file():
        return [source] if source.suffix.lower() in AUDIO_EXTENSIONS else []
    if not source.is_dir():
        raise FileNotFoundError(f"input path does not exist: {source}")
    return sorted(
        path for path in source.rglob("*") if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
    )


def _mono_float32(data: np.ndarray) -> np.ndarray:
    audio = np.asarray(data, dtype=np.float32)
    if audio.ndim == 2:
        audio = np.mean(audio, axis=1, dtype=np.float32)
    elif audio.ndim != 1:
        raise ValueError(f"unsupported audio shape: {audio.shape}")
    if not np.all(np.isfinite(audio)):
        audio = np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0)
    return np.ascontiguousarray(audio, dtype=np.float32)


def _resample(audio: np.ndarray, source_rate: int) -> np.ndarray:
    if source_rate == SAMPLE_RATE:
        return np.ascontiguousarray(audio, dtype=np.float32)
    if source_rate <= 0:
        raise ValueError(f"invalid source sample rate: {source_rate}")
    from scipy.signal import resample_poly

    divisor = math.gcd(int(source_rate), SAMPLE_RATE)
    result = resample_poly(
        audio,
        SAMPLE_RATE // divisor,
        int(source_rate) // divisor,
    )
    return np.ascontiguousarray(result, dtype=np.float32)


def _decode_with_soundfile(path: Path) -> AudioRecord:
    import soundfile as sf

    data, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    audio = _resample(_mono_float32(data), int(sample_rate))
    return AudioRecord(path, audio, audio.size / SAMPLE_RATE, "soundfile")


def _decode_with_ffmpeg(path: Path, ffmpeg: str) -> AudioRecord:
    command = [
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(path),
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "pipe:1",
    ]
    completed = subprocess.run(command, capture_output=True, check=False)
    if completed.returncode != 0:
        error = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed: {error or completed.returncode}")
    audio = np.frombuffer(completed.stdout, dtype="<f4").copy()
    return AudioRecord(path, _mono_float32(audio), audio.size / SAMPLE_RATE, "ffmpeg")


def decode_audio(path: Path, ffmpeg: str | None = None) -> AudioRecord:
    try:
        return _decode_with_soundfile(path)
    except Exception as soundfile_error:
        executable = ffmpeg or shutil.which("ffmpeg")
        if not executable:
            raise RuntimeError(
                f"soundfile could not decode {path} and ffmpeg is unavailable: {soundfile_error}"
            ) from soundfile_error
        try:
            return _decode_with_ffmpeg(path, executable)
        except Exception as ffmpeg_error:
            raise RuntimeError(
                f"cannot decode {path}; soundfile: {soundfile_error}; ffmpeg: {ffmpeg_error}"
            ) from ffmpeg_error


def iter_audio_chunks(audio: np.ndarray, chunk_seconds: float) -> Iterable[np.ndarray]:
    chunk_samples = max(HOP_LENGTH, int(round(float(chunk_seconds) * SAMPLE_RATE)))
    for offset in range(0, audio.size, chunk_samples):
        chunk = audio[offset : offset + chunk_samples]
        if chunk.size >= HOP_LENGTH:
            yield np.ascontiguousarray(chunk, dtype=np.float32)


def filter_f0(raw_f0: Sequence[float]) -> FilteredF0:
    """Remove invalid/range failures and isolated, obvious octave spikes."""

    values = np.asarray(raw_f0, dtype=np.float64).reshape(-1)
    finite_positive = np.isfinite(values) & (values > 0)
    invalid_frames = int(np.count_nonzero((values != 0) & ~finite_positive))
    in_range = finite_positive & (values >= F0_MIN) & (values <= F0_MAX)
    out_of_range_frames = int(np.count_nonzero(finite_positive & ~in_range))
    midi = np.zeros(values.shape, dtype=np.float64)
    midi[in_range] = 69.0 + 12.0 * np.log2(values[in_range] / 440.0)
    octave_error = np.zeros(values.shape, dtype=bool)
    if values.size >= 3:
        triplets = in_range[:-2] & in_range[1:-1] & in_range[2:]
        neighbor_delta = np.abs(midi[:-2] - midi[2:])
        from_left = np.abs(midi[1:-1] - midi[:-2])
        from_right = np.abs(midi[1:-1] - midi[2:])
        octave_error[1:-1] = (
            triplets & (neighbor_delta <= 3.0) & (from_left >= 8.0) & (from_right >= 8.0)
        )
    keep = in_range & ~octave_error
    return FilteredF0(
        values_hz=np.ascontiguousarray(values[keep], dtype=np.float64),
        invalid_frames=invalid_frames,
        out_of_range_frames=out_of_range_frames,
        octave_error_frames=int(np.count_nonzero(octave_error)),
    )


def calculate_quantiles(f0_hz: np.ndarray) -> tuple[float, ...]:
    values = np.asarray(f0_hz, dtype=np.float64)
    if values.ndim != 1 or values.size == 0:
        raise ValueError("no valid voiced F0 frames were extracted")
    midi = 69.0 + 12.0 * np.log2(values / 440.0)
    result = tuple(float(value) for value in np.percentile(midi, [1, 5, 10, 25, 50, 75, 90, 95, 99]))
    if any(left >= right for left, right in zip(result, result[1:])):
        raise ValueError(
            "pitch quantiles are not strictly increasing; the calibration material lacks range"
        )
    return result


def _create_rmvpe(checkpoint: Path, device: str, is_half: bool):
    from infer.lib.rmvpe import RMVPE

    return RMVPE(str(checkpoint), is_half=is_half, device=device, use_jit=False)


def _resolve_device(requested: str) -> str:
    if requested != "auto":
        return requested
    import torch

    return "cuda:0" if torch.cuda.is_available() else "cpu"


def build_profile(args: argparse.Namespace) -> tuple[F0Profile, dict]:
    files = discover_audio_files(Path(args.input))
    if not files:
        raise RuntimeError(f"no supported audio files found under {args.input}")
    checkpoint = Path(args.checkpoint).resolve()
    if not checkpoint.is_file():
        raise FileNotFoundError(f"RMVPE checkpoint does not exist: {checkpoint}")
    device = _resolve_device(args.device)
    if args.half and not device.startswith("cuda"):
        raise RuntimeError("float16 RMVPE profile extraction requires a CUDA device")
    extractor = _create_rmvpe(checkpoint, device, args.half)
    voiced_parts: list[np.ndarray] = []
    failures: list[dict[str, str]] = []
    total_duration = 0.0
    decoded_files = 0
    decoder_counts: dict[str, int] = {}
    invalid_frames = 0
    out_of_range_frames = 0
    octave_error_frames = 0
    for index, path in enumerate(files, start=1):
        print(f"[{index}/{len(files)}] {path}", flush=True)
        try:
            record = decode_audio(path, args.ffmpeg)
            decoded_files += 1
            total_duration += record.duration_seconds
            decoder_counts[record.decoder] = decoder_counts.get(record.decoder, 0) + 1
            for chunk in iter_audio_chunks(record.samples, args.chunk_seconds):
                raw_f0 = extractor.infer_from_audio(chunk, thred=args.threshold)
                filtered = filter_f0(raw_f0)
                invalid_frames += filtered.invalid_frames
                out_of_range_frames += filtered.out_of_range_frames
                octave_error_frames += filtered.octave_error_frames
                if filtered.values_hz.size:
                    voiced_parts.append(filtered.values_hz)
        except Exception as exc:
            failures.append({"path": str(path), "error": str(exc)})
            print(f"warning: {path}: {exc}", file=sys.stderr, flush=True)
    if not voiced_parts:
        raise RuntimeError("RMVPE produced no valid voiced frames")
    voiced_hz = np.concatenate(voiced_parts)
    quantiles = calculate_quantiles(voiced_hz)
    voiced_frames = int(voiced_hz.size)
    voiced_seconds = voiced_frames * HOP_LENGTH / SAMPLE_RATE
    target_binding = None
    if args.profile_type == "target":
        if not args.target_model:
            raise RuntimeError("target profiles require --target-model")
        target_model = Path(args.target_model).resolve()
        if not target_model.is_file():
            raise FileNotFoundError(f"target RVC model does not exist: {target_model}")
        target_binding = TargetBinding(
            model_id=args.model_id or target_model.stem,
            model_sha256=sha256_file(target_model),
            profile_revision=args.profile_revision,
        )
    source_summary = {
        "audio_files_discovered": len(files),
        "audio_files_decoded": decoded_files,
        "audio_files_failed": len(failures),
        "total_audio_seconds": round(total_duration, 6),
        "valid_voiced_seconds": round(voiced_seconds, 6),
        "invalid_f0_frames": invalid_frames,
        "out_of_range_f0_frames": out_of_range_frames,
        "octave_error_frames": octave_error_frames,
        "decoder_counts": decoder_counts,
    }
    signature = RmvpeSignature(
        name="rmvpe",
        implementation=RMVPE_IMPLEMENTATION,
        checkpoint_sha256=sha256_file(checkpoint),
        threshold=float(args.threshold),
        sample_rate=SAMPLE_RATE,
        hop_length=HOP_LENGTH,
        f0_min=F0_MIN,
        f0_max=F0_MAX,
        precision="float16" if args.half else "float32",
    )
    profile = F0Profile(
        schema_version=1,
        profile_type=args.profile_type,
        status=args.status,
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=voiced_frames,
        voiced_seconds=voiced_seconds,
        quantiles=quantiles,
        target_binding=target_binding,
        source_summary=source_summary,
    )
    profile = F0Profile.from_mapping(profile.to_dict())
    report = {
        **source_summary,
        "profile_type": args.profile_type,
        "profile_status": args.status,
        "valid_f0_frames": voiced_frames,
        "f0_hz_median": float(np.median(voiced_hz)),
        "f0_midi_p10": quantiles[2],
        "f0_midi_p50": quantiles[4],
        "f0_midi_p90": quantiles[6],
        "excluded_f0_frames": invalid_frames + out_of_range_frames + octave_error_frames,
        "failures": failures,
        "device": device,
        "precision": signature.precision,
    }
    return profile, report


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="audio file or recursively scanned directory")
    parser.add_argument("--output", required=True, help="destination .json profile")
    parser.add_argument("--type", dest="profile_type", choices=("user", "target"), required=True)
    parser.add_argument("--status", choices=("preview", "formal"), default="formal")
    parser.add_argument("--extractor", choices=("rmvpe",), default="rmvpe")
    parser.add_argument("--checkpoint", default=str(PROJECT_ROOT / "assets" / "rmvpe" / "rmvpe.pt"))
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--half", action="store_true", help="use and record float16 RMVPE")
    parser.add_argument("--chunk-seconds", type=float, default=DEFAULT_CHUNK_SECONDS)
    parser.add_argument("--ffmpeg", help="optional ffmpeg executable for formats unsupported by soundfile")
    parser.add_argument("--target-model", help="required RVC .pth for a target profile")
    parser.add_argument("--model-id", help="stable target model ID; defaults to the model filename stem")
    parser.add_argument("--profile-revision", default="1")
    parser.add_argument("--report", help="optional report JSON path")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if not 0.0 < args.threshold < 1.0:
        raise SystemExit("--threshold must be between 0 and 1")
    if args.chunk_seconds <= 0:
        raise SystemExit("--chunk-seconds must be positive")
    try:
        profile, report = build_profile(args)
        output = Path(args.output).resolve()
        save_f0_profile(output, profile)
        report_path = Path(args.report).resolve() if args.report else output.with_suffix(output.suffix + ".report.json")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"profile generation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"profile: {output}")
    print(f"report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
