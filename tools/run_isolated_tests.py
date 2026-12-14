"""Run the suite with isolated settings and write its test report."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import unittest


def _flatten(item):
    if isinstance(item, unittest.TestSuite):
        for child in item:
            yield from _flatten(child)
    else:
        yield item


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--scratch', required=True)
    parser.add_argument('--report', required=True)
    parser.add_argument('--pattern', default='test*.py', help='unittest discovery filename pattern')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    scratch = Path(args.scratch).resolve()
    report_path = Path(args.report).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    for name in ('LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP', 'TORCH_HOME', 'HF_HOME'):
        directory = scratch / name
        directory.mkdir(exist_ok=True)
        os.environ[name] = str(directory)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    # Screenshot-producing UI tests write here; keep them inside the disposable scratch folder.
    previews = scratch / 'previews'
    previews.mkdir(exist_ok=True)
    os.environ.setdefault('RVC_TEST_PREVIEW_DIR', str(previews))
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / 'rvc_ui_layout_prototype'))
    os.chdir(root)
    # Match production startup: bundled fonts must be installed before metrics/layout tests.
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase
    qt_app = QApplication.instance() or QApplication([])
    for font in sorted((root / 'rvc_ui_layout_prototype' / 'fonts').glob('*.otf')):
        QFontDatabase.addApplicationFont(str(font))
    started = time.perf_counter()
    suite = unittest.defaultTestLoader.discover(str(root / 'tests'), pattern=args.pattern)
    # Running nested suites caused Windows Qt heap corruption in test_file_preflight.
    # Flatten without changing test order.
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(_flatten(suite)))
    report = dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped), seconds=time.perf_counter()-started,
                  successful=result.wasSuccessful(), root=str(root), executable=sys.executable,
                  failure_details=[(str(test), detail) for test, detail in result.failures+result.errors])
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    # Windows multiprocessing workers import this module during spawn.
    raise SystemExit(main())
