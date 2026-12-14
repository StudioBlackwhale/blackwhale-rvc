"""Post-install handoff in app.py runs for installed copies only, never for a development profile."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures

ROOT = Path(__file__).resolve().parents[1]


class AppPostInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def _run_main(self, development, acquired=True):
        spec = importlib.util.spec_from_file_location("post_install_app", ROOT / "rvc_ui_layout_prototype" / "app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        seed = MagicMock(return_value=False)
        finish = MagicMock(return_value=None)
        fake_defaults = types.SimpleNamespace(seed_language=seed)
        fake_setup = types.SimpleNamespace(finish_pending_audio=finish)
        profile = types.SimpleNamespace(development=development)
        with patch.object(module, "PROFILE", profile), patch.object(module, "QApplication"), \
                patch.object(module, "SingleInstance") as single, patch.object(module, "MainWindow") as window, \
                patch.dict(sys.modules, {"installation_defaults": fake_defaults, "distribution_setup": fake_setup}):
            single.return_value.acquire.return_value = acquired
            # No restart request: this test covers only the post-install handoff.
            with patch.object(module, "TrayController") as tray, patch.object(module, "set_window_identity"):
                tray.return_value.restart_requested = False
                result = module.main()
            if acquired:
                window.assert_called_once()
            else:
                self.assertEqual(result, 0)
                window.assert_not_called()
        return seed, finish

    def test_development_profile_skips_post_install_handoff(self):
        seed, finish = self._run_main(development=True)
        seed.assert_not_called()
        finish.assert_not_called()

    def test_release_profile_runs_post_install_handoff_once(self):
        seed, finish = self._run_main(development=False)
        seed.assert_called_once()
        finish.assert_called_once()

    def test_second_launch_never_repeats_post_install_handoff(self):
        seed, finish = self._run_main(development=False, acquired=False)
        seed.assert_not_called()
        finish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
