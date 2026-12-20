"""Offline development check for file conversion on an explicit AMD or Intel GPU."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def options(argv):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("source", type=Path, help="local audio file")
    p.add_argument("model", type=Path, help="trusted local v2 F0 checkpoint")
    p.add_argument("output", type=Path, help="new WAV file")
    p.add_argument("--cache", required=True, type=Path, help="private ONNX cache directory")
    p.add_argument("--device-id", required=True, type=int, help="DXGI hardware adapter number")
    p.add_argument("--pitch", required=True, type=int, choices=range(-24, 25), metavar="SEMITONES")
    p.add_argument("--index", type=Path)
    p.add_argument("--index-rate", type=float, default=0.0)
    p.add_argument("--rms-mix", type=float, default=1.0)
    p.add_argument("--protect", type=float, default=0.5)
    p.add_argument("--filter-radius", type=int, default=0, choices=(0, 3, 5, 7))
    p.add_argument("--input-denoise", action="store_true")
    p.add_argument("--output-denoise", action="store_true")
    args = p.parse_args(argv)
    if args.device_id < 0 or not 0 <= args.index_rate <= 1 or not 0 <= args.rms_mix <= 1 or not 0 <= args.protect <= .5:
        p.error("Out-of-range device or conversion setting")
    if bool(args.index) != bool(args.index_rate):
        p.error("Specify both --index and a positive --index-rate, or neither")
    for key in ("source", "model", "index", "cache", "output"):
        path = getattr(args, key)
        if path is not None:
            if key in ("source", "model", "index") and not path.is_file():
                p.error(f"Missing {key} file")
            setattr(args, key, path.absolute())
    if args.model.suffix.lower() != ".pth" or (args.index and args.index.suffix.lower() != ".index"):
        p.error("Expected .pth and optional .index files")
    if (args.output.suffix.lower() != ".wav" or os.path.lexists(args.output)
            or not args.output.parent.is_dir()):
        p.error("Use an unused WAV path in an existing directory")
    return args


def main(argv=None):
    args = options(argv)
    os.environ.update(BLACKWHALE_COMPUTE="cpu", BLACKWHALE_RUNTIME_LAYOUT="unified",
                      HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    os.environ.pop("BLACKWHALE_RUNTIME", None)
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]
    from file_conversion import FileConversionEngine, FileJob, FileSettings
    from infer.modules.onnx.winml_backend import WindowsML

    settings = FileSettings(model_path=str(args.model), index_path=str(args.index or ""),
                            pitch=args.pitch, index_rate=args.index_rate,
                            rms_mix_rate=args.rms_mix, protect=args.protect,
                            filter_radius=args.filter_radius, dpdfnet_enabled=args.input_denoise,
                            output_noise_cancel=args.output_denoise)
    engine = FileConversionEngine(windows_ml=WindowsML(args.cache, args.device_id),
                                  winml_progress=lambda stage: print(stage, flush=True))
    try:
        engine.convert(FileJob(str(args.source), str(args.output)), settings)
        print(engine.net_g.session.device["Description"], args.output, flush=True)
    finally:
        engine.release()


if __name__ == "__main__":
    main()
