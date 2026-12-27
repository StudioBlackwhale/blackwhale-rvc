"""Run the suite with isolated settings and write its test report."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import threading
import traceback
import unittest


def _flatten(item):
    if isinstance(item, unittest.TestSuite):
        for child in item:
            yield from _flatten(child)
    else:
        yield item


class _CallbackResult(unittest.TextTestResult):
    """Route errors outside unittest's call stack into its normal error report."""

    def startTestRun(self):
        super().startTestRun()
        self._pending_errors = []
        self._previous_hooks = sys.excepthook, threading.excepthook, sys.unraisablehook
        sys.excepthook = self._uncaught
        threading.excepthook = self._thread_error
        sys.unraisablehook = self._unraisable

    def _record(self, origin, kind, error, tb):
        # Never keep thread objects, QObjects, frames or tracebacks alive.
        detail = ''.join(traceback.format_exception(kind, error, tb))
        self._pending_errors.append((origin, detail))

    def _uncaught(self, kind, error, tb):
        self._record('uncaught event callback', kind, error, tb)

    def _thread_error(self, args):
        if args.exc_type is not SystemExit:
            self._record('uncaught worker error', args.exc_type, args.exc_value, args.exc_traceback)

    def _unraisable(self, args):
        self._record('unraisable exception', args.exc_type, args.exc_value, args.exc_traceback)

    def stopTestRun(self):
        try:
            # Deliver queued zero-delay work even in a single-module test run.
            from PySide6.QtCore import QCoreApplication, QEvent
            if QCoreApplication.instance() is not None:
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                QCoreApplication.processEvents()
        finally:
            sys.excepthook, threading.excepthook, sys.unraisablehook = self._previous_hooks
            for source, detail in self._pending_errors:
                case = unittest.FunctionTestCase(_callback, description=source)
                self.errors.append((case, source + '\n' + detail))
            super().stopTestRun()


def _callback():
    """Placeholder for a failure with no synchronous unittest method."""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--scratch', required=True)
    parser.add_argument('--report', required=True)
    parser.add_argument('--runtime-root', type=Path)
    parser.add_argument('--asset-root', type=Path)
    parser.add_argument('--pattern', default='test*.py', help='unittest discovery filename pattern')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    scratch = Path(args.scratch).resolve()
    report_path = Path(args.report).resolve()
    runtime = Path(sys.prefix).resolve()
    if args.runtime_root:
        expected = args.runtime_root.resolve(strict=True)
        if (runtime != expected or Path(sys.executable).resolve().parent != expected
                or (root / 'runtime').resolve(strict=True) != expected):
            parser.error('Selected Python and runtime junction must match --runtime-root')
    if args.asset_root and (root / 'assets').resolve(strict=True) != args.asset_root.resolve(strict=True):
        parser.error('Assets junction does not match --asset-root')
    scratch.mkdir(parents=True, exist_ok=True)
    for name in ('LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP', 'TORCH_HOME', 'HF_HOME',
                 'NUMBA_CACHE_DIR', 'MPLCONFIGDIR', 'XDG_CACHE_HOME', 'CUDA_CACHE_PATH'):
        directory = scratch / name
        directory.mkdir(exist_ok=True)
        os.environ[name] = str(directory)
    # Prevent overrides from loading another runtime's dependencies or shared settings.
    for name in ('NEWRVC_DEPENDENCY_ROOT', 'BLACKWHALE_RUNTIME', 'RVC_DATA_DIR', 'RVC_CACHE_DIR'):
        os.environ.pop(name, None)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    # Screenshot-producing UI tests write here; keep them inside the disposable scratch folder.
    previews = scratch / 'previews'
    previews.mkdir(exist_ok=True)
    os.environ['RVC_TEST_PREVIEW_DIR'] = str(previews)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / 'rvc_ui_layout_prototype'))
    os.chdir(root)
    # Match production startup: bundled fonts must be installed before metrics/layout tests.
    import PySide6
    if not PySide6.__file__:
        parser.error('Incomplete PySide6 installation in the selected runtime')
    if args.runtime_root and runtime not in Path(PySide6.__file__).resolve().parents:
        parser.error('PySide6 was imported from outside the selected runtime')
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase
    qt_app = QApplication.instance() or QApplication([])
    if qt_app.platformName() != 'offscreen':
        parser.error('UI tests require an offscreen clipboard and display')
    for font in sorted((root / 'rvc_ui_layout_prototype' / 'fonts').glob('*.otf')):
        QFontDatabase.addApplicationFont(str(font))
    started = time.perf_counter()
    suite = unittest.defaultTestLoader.discover(str(root / 'tests'), pattern=args.pattern)
    # Running nested suites caused Windows Qt heap corruption in test_file_preflight.
    # Flatten without changing test order.
    runner = unittest.TextTestRunner(verbosity=2, resultclass=_CallbackResult)
    result = runner.run(unittest.TestSuite(_flatten(suite)))
    successful = result.wasSuccessful() and result.testsRun > 0
    if not result.testsRun:
        print(f'No tests matched {args.pattern!r}', file=sys.stderr)
    report = dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped), seconds=time.perf_counter()-started,
                  successful=successful, pattern=args.pattern, root=str(root),
                  executable=sys.executable, python=sys.version.split()[0], runtime=str(runtime),
                  assets=str((root / 'assets').resolve()), pyside=PySide6.__version__,
                  qt=qVersion(), platform=qt_app.platformName(),
                  failure_details=[(str(test), detail) for test, detail in result.failures+result.errors])
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return 0 if successful else 1


if __name__ == '__main__':
    # Windows multiprocessing workers import this module during spawn.
    raise SystemExit(main())
