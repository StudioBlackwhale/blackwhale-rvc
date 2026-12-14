"""Run each test module in an isolated process, then run timing tests alone."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys


def run_module(source, root, scratch):
    state = scratch / source.stem
    state.mkdir()
    report = state / "report.json"
    env = os.environ.copy()
    env.update(TEMP=str(state), TMP=str(state), NUMBA_CACHE_DIR=str(state / "numba"),
               MPLCONFIGDIR=str(state / "mpl"), RVC_TEST_PREVIEW_DIR=str(state / "previews"),
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    command = [sys.executable, "-B", str(root / "tools" / "run_isolated_tests.py"),
               "--root", str(root), "--pattern", source.name, "--scratch", str(state),
               "--report", str(report)]
    with (state / "tests.log").open("wb") as log:
        try:
            result = subprocess.run(command, cwd=root, env=env, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=750)
        except subprocess.TimeoutExpired:
            return {"module": source.stem, "successful": False, "error": "timeout"}
    if not report.is_file():
        return {"module": source.stem, "successful": False, "exit_code": result.returncode}
    data = json.loads(report.read_text(encoding="utf-8"))
    data["module"] = source.stem
    data["successful"] = data["successful"] and result.returncode == 0 and data["run"] > 0
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True, help="New directory for this run")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    root = Path(__file__).resolve().parents[1]
    scratch = args.scratch.resolve()
    scratch.mkdir(parents=True)
    modules = sorted((root / "tests").rglob("test*.py"))
    if not modules or len({path.name for path in modules}) != len(modules):
        parser.error("Module discovery requires a nonempty set of unique test filenames")
    # Its 0.2 ms mean latency budget must be measured without concurrent test workers.
    timing_module = "test_personal_pitch_stability.py"
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        tasks = [pool.submit(run_module, path, root, scratch)
                 for path in modules if path.name != timing_module]
        results = [task.result() for task in tasks]
    for path in modules:
        if path.name == timing_module:
            results.append(run_module(path, root, scratch))
    (scratch / "index.json").write_text(json.dumps(results, indent=2, ensure_ascii=False),
                                        encoding="utf-8")
    print(f"{sum(row.get('run', 0) for row in results)} tests across {len(results)} modules")
    for row in results:
        if not row["successful"]:
            print(f"Failed: {row['module']} (see its tests.log)")
    return 0 if all(row["successful"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
