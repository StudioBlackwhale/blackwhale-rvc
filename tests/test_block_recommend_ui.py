"""Block recommendation dialog and its model-menu entry (measurement faked)."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

import test_model_settings as fixtures
import block_recommend as rec
import block_recommend_dialog as dialog_mod
import realtime_backend
from widgets import LinkedSliderRow

main_window = fixtures.main_window


class FakeJob:
    def __init__(self, result=None, error=None, wait=None):
        self.result, self.error, self.wait = result, error, wait
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def run(self, progress=None):
        progress("load", 0)
        progress("probe", 25)
        while self.wait is not None and not self.cancelled:
            time.sleep(0.01)
        if self.cancelled:
            raise rec.Cancelled()
        if self.error:
            raise RuntimeError(self.error)
        return self.result


def found_result():
    probe = rec.Probe(23, tuple([80.0] * 99 + [150.0]), True, confirm=True)
    result = rec.Recommendation(current_ticks=50, criteria=rec.STABLE, recommended_ticks=23,
                                probes=[probe], samplerate=48000)
    return result


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, job):
        settings = SimpleNamespace(block_time=0.5, n_cpu=4)
        self.criteria_seen = []

        def factory(s, criteria):
            self.criteria_seen.append(criteria)
            return job
        dialog = dialog_mod.BlockRecommendDialog("Model", settings, factory)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def wait_worker(self, dialog):
        for _ in range(500):
            self.app.processEvents()
            if dialog._state != "measuring":
                return
            time.sleep(0.01)
        self.fail("worker did not finish")

    def test_found_result_offers_apply_and_returns_the_choice(self):
        dialog = self.make(FakeJob(found_result()))
        dialog.fast_radio.setChecked(True)
        dialog.primary_button.click()
        self.assertEqual(self.criteria_seen, [rec.LOW_LATENCY])
        self.wait_worker(dialog)
        self.assertEqual(dialog._state, "found")
        self.assertIn("0.50", dialog.value_label.text())
        self.assertIn("0.23", dialog.value_label.text())
        self.assertIn("80", dialog.body.text())
        self.assertIn("150", dialog.body.text())
        self.assertIn("95", dialog.body.text())
        self.assertIn("-270", dialog.body.text())
        self.assertTrue(dialog.cancel_button.isVisible() or not dialog.isVisible())
        dialog.primary_button.click()
        self.assertEqual(dialog.chosen, {"block_time": 0.23, "processes": None})
        self.assertEqual(dialog.result(), 1)  # QDialog.Accepted

    def test_not_found_and_failure_only_close(self):
        for job in (FakeJob(rec.Recommendation(50, rec.STABLE, reason="no_passing_block")),
                    FakeJob(error="CUDA out of memory")):
            dialog = self.make(job)
            dialog.primary_button.click()
            self.wait_worker(dialog)
            self.assertIn(dialog._state, ("none", "failed"))
            dialog.primary_button.click()
            self.assertIsNone(dialog.chosen)

    def test_cancel_during_measurement_stops_the_job_and_closes(self):
        job = FakeJob(found_result(), wait=True)
        dialog = self.make(job)
        dialog.primary_button.click()
        self.app.processEvents()
        dialog.cancel_button.click()
        self.assertTrue(job.cancelled)
        self.wait_worker(dialog)
        self.assertIsNone(dialog.chosen)
        self.assertEqual(dialog._state, "closed")

    def test_closing_while_measuring_cancels_instead(self):
        job = FakeJob(found_result(), wait=True)
        dialog = self.make(job)
        dialog.primary_button.click()
        dialog.reject()
        self.assertTrue(job.cancelled)
        self.wait_worker(dialog)


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.messages = []
        p = patch.object(main_window.AppMessageDialog, "exec", lambda d: self.messages.append(d.windowTitle()) or 1)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(realtime_backend.RealtimeSettings, "from_state",
                         staticmethod(lambda state: SimpleNamespace(
                             model_path=state["model_path"],
                             block_time=state["parameters"]["サンプリング長さ"],
                             n_cpu=state["parameters"]["プロセス数"])))
        p.start()
        self.addCleanup(p.stop)

    def row(self, title):
        return next(r for r in self.window.findChildren(LinkedSliderRow) if r.title == title)

    def test_menu_has_the_entry_after_the_shortcut_entry(self):
        actions = [a.text() for a in self.window.create_model_menu("a").actions() if a.text()]
        index = actions.index("切り替えショートカットを設定")
        self.assertEqual(actions[index:index + 2], ["切り替えショートカットを設定", "サンプリング長の推奨"])

    def test_apply_sets_block_and_processes_without_saving(self):
        before = main_window.PRESETS_PATH.read_text(encoding="utf-8")

        def fake_exec(dialog):
            dialog.chosen = {"block_time": 0.23, "processes": self.row("プロセス数").maximum}
            return 1
        with patch.object(dialog_mod.BlockRecommendDialog, "exec", fake_exec):
            self.window.open_block_recommendation("a")
        self.assertAlmostEqual(self.row("サンプリング長さ").value_box.value(), 0.23)
        self.assertEqual(self.row("プロセス数").value_box.value(), self.row("プロセス数").maximum)
        self.assertEqual(main_window.PRESETS_PATH.read_text(encoding="utf-8"), before)
        self.assertAlmostEqual(self.window.runtime_state["parameters"]["サンプリング長さ"], 0.23)

    def test_other_model_is_selected_first(self):
        seen = []

        def fake_exec(dialog):
            seen.append(self.window.selected_preset_id)
            return 0
        with patch.object(dialog_mod.BlockRecommendDialog, "exec", fake_exec):
            self.window.open_block_recommendation("b")
        self.assertEqual(seen, ["b"])

    def test_blocked_while_converting(self):
        self.window.backend_controller.is_running = True
        with patch.object(dialog_mod.BlockRecommendDialog, "exec", MagicMock()) as exec_:
            self.window.open_block_recommendation("a")
        exec_.assert_not_called()
        self.assertEqual(self.messages, ["サンプリング長の推奨"])

    def test_realtime_model_is_released_before_measuring_and_preloaded_after(self):
        controller = self.window.backend_controller
        order = []
        controller.release_model.side_effect = lambda **kw: order.append("release") or True
        files = SimpleNamespace(is_running=False, engine=MagicMock())
        files.engine.release.side_effect = lambda: order.append("release_files")
        with patch.object(dialog_mod.BlockRecommendDialog, "exec", lambda d: order.append("measure") or 0), \
                patch.object(self.window, "file_conversion", files, create=True), \
                patch.object(self.window, "_request_backend_preload", lambda: order.append("preload")):
            self.window.open_block_recommendation("a")
        self.assertEqual(order, ["release", "release_files", "measure", "preload"])

    def test_no_measurement_when_the_load_cannot_be_stopped(self):
        controller = self.window.backend_controller
        controller.release_model.side_effect = lambda **kw: False
        with patch.object(dialog_mod.BlockRecommendDialog, "exec", MagicMock()) as exec_:
            self.window.open_block_recommendation("a")
        exec_.assert_not_called()
        self.assertEqual(self.messages, ["サンプリング長の推奨"])


if __name__ == "__main__":
    unittest.main()
