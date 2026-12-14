"""Command-line block recommendation for a saved model (read-only; no devices, no UI).

Reads presets.json / ui_state.json from a data folder WITHOUT writing them,
loads the model on the GPU like the app, measures and prints the result.

    runtime\\python.exe tools\\recommend_block.py --data-root <data> --model "<name>"
        [--criteria stable|low_latency] [--saved] [--json out.json]

Without --saved the screen state stored in ui_state.json is used (what the app
would measure for the selected model); --saved uses the model's saved settings.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "rvc_ui_layout_prototype"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import block_recommend as rec  # noqa: E402
from block_benchmark import RecommendationJob  # noqa: E402
from model_settings import max_processes, migrate_parameters  # noqa: E402
from realtime_backend import RealtimeSettings  # noqa: E402


def load_state(data_root: Path, model_name: str, saved: bool) -> dict:
    presets = json.loads((data_root / "presets.json").read_text(encoding="utf-8"))
    ui_state = json.loads((data_root / "ui_state.json").read_text(encoding="utf-8"))
    preset = next((p for p in presets if p.get("name") == model_name), None)
    if preset is None:
        names = ", ".join(str(p.get("name")) for p in presets)
        raise SystemExit(f"model not found: {model_name} (available: {names})")
    state = dict(ui_state)
    state.update(model_path=preset.get("model_path", ""), index_path=preset.get("index_path", ""))
    values = (preset.get("settings") or {}).get("values") or {}
    if saved or ui_state.get("preset_id") != preset.get("id"):
        if not values:
            raise SystemExit("this model has no saved settings; select it in the app or omit --saved")
        state.update({k: v for k, v in values.items() if k != "parameters"})
        state["parameters"] = migrate_parameters(values.get("parameters") or {})
    # Measurement never opens devices; names only satisfy validation.
    state.setdefault("audio_input", "benchmark")
    state.setdefault("audio_output", "benchmark")
    state["audio_input"] = state.get("audio_input") or "benchmark"
    state["audio_output"] = state.get("audio_output") or "benchmark"
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--criteria", choices=sorted(rec.CRITERIA), default="stable")
    parser.add_argument("--saved", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    # configs.config.Config parses sys.argv itself while the model loads and exits on
    # options it does not know (--data-root ...): hand it a clean command line.
    sys.argv = sys.argv[:1]

    settings = RealtimeSettings.from_state(load_state(args.data_root, args.model, args.saved))
    print(f"model={settings.model_path} f0={settings.f0method} block={settings.block_time} "
          f"extra={settings.extra_time} fade={settings.fade_time} lookahead={settings.lookahead_time} "
          f"dpdfnet={settings.dpdfnet_enabled}")

    def progress(stage, value):
        label = {"load": "loading", "processes": f"processes {value}",
                 "confirm": f"confirm {value / 100:.2f}s"}.get(stage, f"probe {value / 100:.2f}s")
        print(label, flush=True)

    job = RecommendationJob(settings, rec.CRITERIA[args.criteria], max_processes=max_processes())
    result = job.run(progress=progress)
    rows = [{"block_s": p.ticks / 100, "confirm": p.confirm, "passed": p.passed, "blocks": len(p.samples_ms),
             "p50_ms": round(p.p50_ms, 2), "p95_ms": round(p.p95_ms, 2), "max_ms": round(p.max_ms, 2)}
            for p in result.probes]
    for row in rows:
        print(row)
    summary = {"samplerate": result.samplerate, "criteria": args.criteria,
               "current_s": result.current_ticks / 100,
               "recommended_s": result.recommended_ticks / 100 if result.found else None,
               "reason": result.reason, "processes": result.processes,
               "process_p95_ms": result.process_results, "probes": rows}
    print(json.dumps({k: v for k, v in summary.items() if k != "probes"}, ensure_ascii=False))
    if args.json:
        args.json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result.found else 2


if __name__ == "__main__":
    raise SystemExit(main())
