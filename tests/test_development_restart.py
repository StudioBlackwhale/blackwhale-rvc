"""Restart ordering without launching real audio or changing personal settings."""
from contextlib import ExitStack
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]


def _load_entry_point():
    # Load the client's app.py by path. A bare "import app" resolves to
    # tools/app.py once a tools module has put tools/ first on sys.path.
    spec = importlib.util.spec_from_file_location(
        "development_restart_app", ROOT / "rvc_ui_layout_prototype" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


entry = _load_entry_point()
from desktop_integration import TrayController  # noqa: E402  (app.py set up the path)


class RestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # main() still creates real icons and fonts while QApplication itself is
        # patched. Without a real application object Qt aborts the whole
        # process, which happened whenever this file ran on its own.
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_launches_same_development_installation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            launcher = root / 'BlackwhaleRVC-Dev.exe'
            launcher.touch()
            with patch.object(entry, 'PROFILE', SimpleNamespace(development=True)), patch.object(entry.subprocess, 'Popen') as launch:
                backend = entry.compute_backend
                with patch.dict('os.environ', {backend.ENV_BACKEND: backend.CPU,
                                               backend.ENV_BLOCKED: 'previous process'}):
                    entry.relaunch_development(root)
                    clean = backend.launch_environment()
                self.assertNotIn(backend.ENV_BACKEND, clean)
                self.assertNotIn(backend.ENV_BLOCKED, clean)
                launch.assert_called_once_with([str(launcher)], cwd=str(root), env=clean, close_fds=True)

    def test_source_fallback_uses_local_windowless_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(entry, 'PROFILE', SimpleNamespace(development=True)), patch.object(entry.subprocess, 'Popen') as launch:
                entry.relaunch_development(root)
                self.assertEqual(launch.call_args.args[0], [str(root/'runtime'/'pythonw.exe'), str(root/'rvc_ui_layout_prototype'/'app.py')])

    def test_release_never_relaunches(self):
        with patch.object(entry, 'PROFILE', SimpleNamespace(development=False)), patch.object(entry.subprocess, 'Popen') as launch:
            entry.relaunch_development('.')
            launch.assert_not_called()

    def test_restart_guard_and_single_request(self):
        controller = MagicMock()
        controller._exiting = False
        controller.restart_requested = False
        controller.app.activeModalWidget.return_value = None
        controller.restart_action = None
        TrayController.restart(controller)
        controller.quit.assert_not_called()
        controller.restart_action = object()
        controller.app.activeModalWidget.return_value = object()
        TrayController.restart(controller)
        controller.quit.assert_not_called()
        controller.app.activeModalWidget.return_value = None
        # An accepted quit starts exiting; a refused one (file conversion kept) returns without it.
        controller.quit.side_effect = lambda: setattr(controller, '_exiting', True)
        TrayController.restart(controller)
        self.assertTrue(controller.restart_requested)
        controller.quit.assert_called_once()
        TrayController.restart(controller)
        controller.quit.assert_called_once()

    def run_lifecycle(self, restart=True, acquired=True, failure=False):
        events = []
        with ExitStack() as stack:
            for name in ('set_process_identity', 'configure_platform', 'set_window_identity', 'QFontDatabase', 'tune_font'):
                stack.enter_context(patch.object(entry, name))
            stack.enter_context(patch.object(entry, 'PROFILE', SimpleNamespace(development=True)))
            # This suite tests shutdown ordering, not initial runtime selection. Do not
            # use real hardware or a saved adapter during a lifecycle test.
            stack.enter_context(patch.object(entry, 'select_compute_runtime', return_value=False))
            application = stack.enter_context(patch.object(entry, 'QApplication')).return_value
            application.exec.side_effect = lambda: events.append('event-loop-ended') or 0
            stack.enter_context(patch.object(entry, 'UI_STATE_PATH')).read_text.return_value = '{}'
            stack.enter_context(patch.object(entry, 'MainWindow'))
            instance = stack.enter_context(patch.object(entry, 'SingleInstance')).return_value
            instance.acquire.return_value = acquired
            instance.close.side_effect = lambda: events.append('lock-released')
            tray = stack.enter_context(patch.object(entry, 'TrayController')).return_value
            tray.restart_requested = restart
            tray.shutdown.side_effect = lambda: events.append('audio-and-window-closed')
            launch = stack.enter_context(patch.object(entry, 'relaunch_development'))
            def relaunch(*args):
                events.append('launch')
                if failure:
                    raise OSError('test failure')
            launch.side_effect = relaunch
            warning = stack.enter_context(patch.object(entry.QMessageBox, 'warning'))
            code = entry.main()
            return code, events, warning.call_count

    def test_restart_only_after_shutdown_and_unlock(self):
        code, events, warnings = self.run_lifecycle()
        self.assertEqual(code, 0)
        self.assertEqual(events, ['event-loop-ended', 'audio-and-window-closed', 'lock-released', 'launch'])
        self.assertEqual(warnings, 0)

    def test_normal_exit_does_not_restart(self):
        self.assertNotIn('launch', self.run_lifecycle(restart=False)[1])

    def test_duplicate_instance_does_not_restart(self):
        self.assertEqual(self.run_lifecycle(acquired=False)[1], ['lock-released'])

    def test_launch_failure_is_reported_after_cleanup(self):
        code, events, warnings = self.run_lifecycle(failure=True)
        self.assertEqual(code, 1)
        self.assertEqual(events[-2:], ['lock-released', 'launch'])
        self.assertEqual(warnings, 1)
