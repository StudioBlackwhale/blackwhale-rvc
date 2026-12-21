"""Inspection races, UI gating, track selection and translated media controls."""
from collections import Counter
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest

import file_mode
from file_media import Inspection, MediaInfo, VIDEO_FORMATS, fingerprint
from file_preflight import PreflightController
from test_file_media import make_video
import test_file_mode as file_mode_tests
import test_model_settings as fixtures
from ui_i18n import tr


class InspectionControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])

    def settle(self, controller):
        for _ in range(500):
            if not controller.is_running:
                return
            QTest.qWait(10)
        self.fail('preflight did not settle')

    def test_new_request_cancels_old_and_rejects_stale_result(self):
        entered, release = threading.Event(), threading.Event()
        calls, accepted = [], []
        def inspect(path, **kwargs):
            calls.append(path)
            if path == 'old':
                entered.set()
                release.wait(2)
            return Inspection(None, 0, path)
        controller = PreflightController(inspector=inspect)
        self.addCleanup(controller.shutdown)
        controller.inspected.connect(lambda path, result: accepted.append(path))
        controller.request([('old', None)])
        self.assertTrue(entered.wait(1))
        controller.request([('obsolete', None)])
        controller.request([('latest', None)])
        release.set()
        self.settle(controller)
        self.assertEqual(calls, ['old', 'latest'])
        self.assertEqual(accepted, ['latest'])

    def test_clearing_queue_and_closing_waits_without_results(self):
        entered = threading.Event()
        def inspect(path, cancel, **kwargs):
            entered.set()
            cancel.wait(2)
            return Inspection(None, 0)
        controller = PreflightController(inspector=inspect)
        accepted = []
        controller.inspected.connect(lambda *args: accepted.append(args))
        controller.request([('slow', 0)])
        self.assertTrue(entered.wait(1))
        controller.request([])
        controller.shutdown()
        QTest.qWait(30)
        self.assertEqual(accepted, [])
        self.assertFalse(controller.is_running)

    def test_unexpected_inspector_error_is_reported_not_left_checking(self):
        controller = PreflightController(inspector=lambda *a, **k: 1 / 0)
        self.addCleanup(controller.shutdown)
        errors = []
        controller.inspected.connect(lambda path, result: errors.append(result.error))
        with self.assertLogs('file_preflight', level='ERROR') as logged:
            controller.request([('bad', None)])
            self.settle(controller)
        self.assertIn('division by zero', '\n'.join(logged.output))
        self.assertEqual(errors, ['音声処理に失敗しました。詳細はログを確認してください。'])

    def test_changed_during_check_and_transient_error_are_retried(self):
        entered, release = threading.Event(), threading.Event()
        calls, results = [], []

        def inspect(path, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            return Inspection(None, 0, 'busy' if len(calls) == 2 else '')

        controller = PreflightController(inspector=inspect)
        self.addCleanup(controller.shutdown)
        controller.inspected.connect(lambda path, result: results.append(result))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'source.wav'
            source.write_bytes(b'first')
            inputs = [(str(source), 0)]
            controller.request(inputs)
            self.assertTrue(entered.wait(2))
            source.write_bytes(b'another file')
            release.set()
            self.settle(controller)
            self.assertIn('変更', results[-1].error)
            controller.request(inputs)
            self.settle(controller)
            self.assertEqual(results[-1].error, 'busy')
            controller.request(inputs)
            self.settle(controller)
            self.assertEqual(results[-1].error, '')
            self.assertEqual(set(controller.request(inputs)), {str(source)})
            self.settle(controller)
            self.assertEqual(len(calls), 3)

    def test_replacing_options_keeps_only_latest_and_ignores_video_format_for_audio(self):
        entered, release = threading.Event(), threading.Event()
        calls, accepted = [], []

        def inspect(path, rate, track, **kwargs):
            calls.append(rate)
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            return Inspection(MediaInfo(path, fingerprint(path), (), (), 1), track)

        controller = PreflightController(inspector=inspect)
        self.addCleanup(controller.shutdown)
        controller.inspected.connect(lambda path, result: accepted.append(result))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'audio.wav'
            source.touch()
            inputs = [(str(source), 'all')]
            controller.request(inputs, rate=32000)
            self.assertTrue(entered.wait(2))
            try:
                controller.request(inputs, rate=44100)
                controller.request(inputs, rate=48000)
            finally:
                release.set()
            self.settle(controller)
            self.assertEqual(set(controller.request(inputs, rate=48000, video_format='mp4')), {str(source)})
            self.settle(controller)
            self.assertFalse(controller.is_running)
            self.assertEqual(calls, [32000, 48000])
            self.assertEqual(len(accepted), 1)

    def test_slow_filesystem_checks_run_off_gui_and_allow_queue_edits(self):
        entered, release = threading.Event(), threading.Event()
        gui_thread = threading.get_ident()
        stat_threads, inspected = [], []

        def slow_stamp(path):
            stat_threads.append(threading.get_ident())
            if path == 'removed':
                entered.set()
                release.wait(2)
            return (1, 1)

        def inspect(path, **kwargs):
            inspected.append(path)
            return Inspection(None, 0)

        controller = PreflightController(inspector=inspect)
        self.addCleanup(controller.shutdown)
        with patch('file_preflight.fingerprint', side_effect=slow_stamp):
            controller.request([('removed', 'all')])
            self.assertTrue(entered.wait(1))
            try:
                controller.request([('latest', 'all')])
                self.assertTrue(controller.is_running)
            finally:
                release.set()
            self.settle(controller)
        self.assertEqual(inspected, ['latest'])
        self.assertNotIn(gui_thread, stat_threads)

    def test_completed_conversion_thread_is_deleted_on_gui_thread(self):
        import shiboken6
        from file_conversion import FileConversionController, FileSettings
        controller = FileConversionController(engine=file_mode_tests.FakeEngine())
        self.addCleanup(controller.shutdown)
        controller.start([], FileSettings('unused'))
        worker = controller._worker
        self.settle(controller)
        QTest.qWait(10)
        self.assertFalse(shiboken6.isValid(worker))


class MediaWindowTests(unittest.TestCase):
    setUp = file_mode_tests.FileModeWindowTests.setUp
    enter = file_mode_tests.FileModeWindowTests.enter
    audio_files = file_mode_tests.FileModeWindowTests.audio_files
    wait_checked = file_mode_tests.FileModeWindowTests.wait_checked

    def wait_inspector(self):
        for _ in range(500):
            if not self.window.file_preflight.is_running:
                return
            QTest.qWait(10)
        self.fail('inspector still running')

    def test_list_edits_keep_completed_and_inflight_checks(self):
        w = self.enter()
        ready, active, removed, added = self.audio_files('ready.wav', 'active.wav', 'removed.wav', 'added.wav')
        entered, release = threading.Event(), threading.Event()
        calls = []
        preflight = w.file_preflight.inspector

        def inspect(path, **options):
            calls.append((path, options['rate']))
            if path == active:
                entered.set()
                release.wait(3)
            return preflight(path, **options)

        w.file_preflight.inspector = inspect
        w.add_files([ready])
        self.wait_checked()
        rate = w._file_sample_rate()
        w.add_files([active, removed])
        self.assertTrue(entered.wait(2))
        try:
            w.add_files([added])
            w.file_list.clearSelection()
            w.file_list.setCurrentRow(2)
            w.on_remove_files_clicked()
            self.assertEqual(w.file_list.item(0).data(file_mode.STATUS_ROLE), 'ready')
            self.assertFalse(w.file_convert_button.isEnabled())
        finally:
            release.set()
        self.wait_checked()
        remaining = [ready, active, added]
        self.assertEqual(calls, [(path, rate) for path in remaining])
        self.assertEqual(set(w._file_inspections), set(remaining))
        self.assertTrue(w.file_convert_button.isEnabled())

        w.file_rate_combo.setCurrentIndex(1)
        new_rate = w._file_sample_rate()
        self.assertNotEqual(rate, new_rate)
        self.wait_checked()
        self.assertEqual(Counter(calls), Counter((path, r) for path in remaining for r in (rate, new_rate)))

    def test_empty_checking_and_bad_files_disable_conversion(self):
        w = self.enter()
        self.assertFalse(w.file_convert_button.isEnabled())
        paths = self.audio_files('valid.wav')
        w.add_files(paths)
        self.assertFalse(w.file_convert_button.isEnabled())
        self.wait_checked()
        self.assertTrue(w.file_convert_button.isEnabled())
        broken = self.folder / 'broken.wav'
        broken.write_bytes(b'not audio')
        w.add_files([str(broken)])
        self.wait_inspector()
        self.assertFalse(w.file_convert_button.isEnabled())
        self.assertTrue(w._file_problem())
        w.file_list.clearSelection()
        w.file_list.setCurrentRow(1)
        w.on_remove_files_clicked()
        self.wait_checked()
        self.assertTrue(w.file_convert_button.isEnabled(), (w._file_problem(), w._file_paths(),
                        [w.file_list.item(i).data(file_mode.STATUS_ROLE) for i in range(w.file_list.count())]))
        w.on_clear_files_clicked()
        self.wait_inspector()
        self.assertFalse(w.file_convert_button.isEnabled())
        self.assertEqual(w._file_inspections, {})

    def test_output_changes_force_recheck_and_reject_incompatible_combination(self):
        w = self.enter()
        source = self.folder / 'two.mp4'
        make_video(source)
        w.add_files([str(source)])
        self.wait_checked()
        self.assertEqual(w._file_inspections[str(source)].track, 'all')
        self.assertEqual(w.file_video_combo.findData('webm'), -1)
        w.file_video_combo.setCurrentIndex(w.file_video_combo.findData('mp4'))
        self.wait_checked()
        self.assertEqual(w.file_format_combo.findData('wav'), -1)
        self.assertTrue(w.file_convert_button.isEnabled())
        w.file_rate_combo.setCurrentIndex(1)
        self.assertFalse(w.file_convert_button.isEnabled())
        self.wait_checked()
        self.assertTrue(w.file_convert_button.isEnabled())
        self.assertEqual(w._file_settings().video_format, 'mp4')
        self.assertEqual(w._file_inspections[str(source)].track, 'all')

    def test_video_preferences_restore_without_changing_model_or_realtime_settings(self):
        w = self.enter()
        original = w._collect_runtime_state()
        w.file_video_combo.setCurrentIndex(VIDEO_FORMATS.index('mkv'))
        w.file_format_combo.setCurrentIndex(file_mode.OUTPUT_FORMATS.index('flac'))
        w._store_file_state()
        self.assertEqual(w._collect_runtime_state(), original)
        other = self.fixture.create_window()
        other.enter_file_mode()
        self.assertEqual(other.file_video_combo.currentData(), 'mkv')
        self.assertEqual(other._file_video_format(), '')  # No video has been added yet.
        self.assertEqual(other._file_output_format(), 'flac')

    def test_leaving_cancels_inspection_and_reentering_rechecks_pending_files(self):
        w = self.enter()
        w.add_files(self.audio_files('pending.wav'))
        self.assertTrue(w.leave_file_mode())
        self.assertTrue(w.enter_file_mode())
        self.wait_checked()
        self.assertTrue(w.file_convert_button.isEnabled())

    def test_changed_track_count_is_reprobed_without_manual_selection(self):
        w = self.enter()
        source = self.folder / 'changed.mp4'
        make_video(source)
        w.add_files([str(source)])
        self.wait_checked()
        self.assertEqual(len(w._file_inspections[str(source)].info.tracks), 2)
        make_video(source, audio_tracks=1)
        w._queue_file_preflight()
        self.wait_checked()
        self.assertEqual(len(w._file_inspections[str(source)].info.tracks), 1)
        self.assertTrue(w.file_convert_button.isEnabled())

    def test_atomic_replacement_with_identical_size_and_mtime_invalidates_ready_wav(self):
        w = self.enter()
        path, = self.audio_files('source.wav')
        w.add_files([path])
        self.wait_checked()
        self.assertTrue(w.file_convert_button.isEnabled())
        before = os.stat(path)
        replacement = self.folder / 'replacement.wav'
        replacement.write_bytes(bytes(before.st_size))
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, path)
        after = os.stat(path)
        self.assertEqual((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))
        w._queue_file_preflight()
        self.wait_inspector()
        self.assertTrue(w._file_inspections[path].error)
        self.assertFalse(w.file_convert_button.isEnabled())

    def test_languages_and_layout_have_room_for_media_controls(self):
        w = self.enter()
        self.addCleanup(fixtures.main_window.set_language, 'ja_JP')
        w.show()
        for index, locale in enumerate(('ja_JP', 'ko_KR', 'en_US', 'zh_CN', 'zh_TW')):
            w.language_combo.setCurrentIndex(index)
            QTest.qWait(30)
            self.assertEqual(w.file_video_combo.itemText(0), tr('音声のみ'))
            self.assertFalse(hasattr(w, 'file_check_button'))
            if locale != 'ja_JP':
                self.assertNotEqual(tr('検査中…'), '検査中…')
            for control in (w.file_video_combo, w.file_format_combo, w.file_rate_combo):
                self.assertLessEqual(control.geometry().right(), control.parentWidget().width())
                self.assertLessEqual(control.geometry().bottom(), control.parentWidget().height())
            for button in (w.file_add_button, w.file_remove_button, w.file_clear_button):
                self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width() - 8,
                                     (locale, button.text(), button.width()))
            self.assertLess(w.file_video_combo.geometry().bottom(), w.file_format_combo.y())
