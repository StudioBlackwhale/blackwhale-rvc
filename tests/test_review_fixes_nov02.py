import ast
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch, MagicMock

from PySide6.QtCore import QPoint
import test_model_settings as fixtures
import test_output_fanout as fanout
import main_window as ui
import realtime_backend as backend
from program_settings import ProgramSettingsDialog, encode_backup, recover_restore
from ui_i18n import tr, set_language
from theme_manager import set_dark


class ReviewUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(ui._BLOCKED_SETTINGS.clear)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.hotkeys.api = MagicMock()

    def restore(self, document, accepted=1):
        path = self.fixture.root/'incoming.json'
        path.write_text(json.dumps(document), encoding='utf-8')
        with patch('program_actions.AppMessageDialog') as msg:
            msg.return_value.exec.return_value = accepted
            return self.w.restore_all_settings(path)

    def corrupt(self):
        raw = b'\xff\xfe\x00damaged'
        ui.PRESETS_PATH.write_bytes(raw)
        ui._BLOCKED_SETTINGS[ui.PRESETS_PATH.resolve()] = (ui.PRESETS_PATH, None, 'bad encoding')
        return raw

    def test_protected_restore_preserves_raw_original_and_unblocks(self):
        original = self.corrupt()
        self.assertTrue(self.restore(encode_backup(self.w.presets, self.w._collect_runtime_state())))
        self.assertFalse(ui._BLOCKED_SETTINGS)
        copies = list(self.fixture.root.glob('recovery-*/*'))
        self.assertTrue(any(p.read_bytes() == original for p in copies if p.is_file()))
        self.assertTrue(self.w._save_ui_state())
        self.w.backend_controller.start.assert_not_called()

    def test_protected_failure_rolls_back_exact_non_utf8_bytes(self):
        original = self.corrupt()
        prior = ui.UI_STATE_PATH.read_bytes()
        apply = self.w._apply_live_backup
        calls = []
        def fail_once(*args):
            calls.append(1)
            if len(calls) == 1: raise RuntimeError('injected')
            return apply(*args)
        with patch.object(self.w, '_apply_live_backup', side_effect=fail_once):
            self.assertFalse(self.restore(encode_backup([], {})))
        self.assertEqual(ui.PRESETS_PATH.read_bytes(), original)
        self.assertEqual(ui.UI_STATE_PATH.read_bytes(), prior)
        self.assertTrue(ui._BLOCKED_SETTINGS)

    def test_invalid_backup_and_cancel_leave_protected_files_untouched(self):
        original = self.corrupt()
        self.assertFalse(self.restore({}))
        self.assertFalse(self.restore(encode_backup([], {}), accepted=0))
        self.assertEqual(ui.PRESETS_PATH.read_bytes(), original)
        self.assertEqual(list(self.fixture.root.glob('recovery-*')), [])

    def test_unreadable_original_aborts_recovery(self):
        original = self.corrupt()
        real = Path.read_bytes
        def fail(path):
            if path == ui.PRESETS_PATH: raise PermissionError('locked')
            return real(path)
        with patch.object(Path, 'read_bytes', fail):
            self.assertFalse(self.restore(encode_backup([], {})))
        self.assertEqual(ui.PRESETS_PATH.read_bytes(), original)
        self.assertTrue(ui._BLOCKED_SETTINGS)

    def test_damaged_previous_journal_is_preserved_and_recovery_succeeds(self):
        self.corrupt()
        journal = ui.UI_STATE_PATH.with_name('settings-restore-journal.json')
        journal.write_bytes(b'broken-journal')
        self.assertTrue(self.restore(encode_backup([], {})))
        self.assertFalse(journal.exists())
        self.assertTrue(any(p.read_bytes()==b'broken-journal' for p in self.fixture.root.glob('recovery-*/*') if p.is_file()))

    def test_old_text_journal_remains_compatible(self):
        journal = ui.UI_STATE_PATH.with_name('settings-restore-journal.json')
        journal.write_text(json.dumps(dict(presets='[]', state='{}')), encoding='utf-8')
        recover_restore(ui.PRESETS_PATH, ui.UI_STATE_PATH)
        self.assertEqual(ui.PRESETS_PATH.read_bytes(), b'[]')

    def test_monitor_api_can_be_selected_independently_in_grouped_list(self):
        self.w.audio_host_apis = [dict(index=0,name='ASIO'),dict(index=1,name='Windows WASAPI')]
        self.w.audio_devices = [dict(index=3,name='Interface',hostapi=0,max_output_channels=2),
                               dict(index=7,name='Headphones',hostapi=1,max_output_channels=2)]
        self.w.audio_host_combo.clear(); self.w.audio_host_combo.addItem('ASIO',0)
        self.w._populate_monitor_devices(dict(name='',index=None,hostapi_name='ASIO'))
        self.assertFalse(hasattr(self.w, 'audio_monitor_host_combo'))
        items = [self.w.audio_monitor_combo.itemData(i) for i in range(self.w.audio_monitor_combo.count())]
        self.assertEqual([i['name'] for i in items if i.get('index') is not None], ['Headphones', 'Interface'])
        self.w.audio_monitor_combo.setCurrentIndex(1)
        self.assertEqual(self.w._collect_runtime_state()['audio_monitor_host'], 'Windows WASAPI')
        self.assertEqual(self.w.audio_host_combo.currentText(), 'ASIO')

    def test_device_error_preserves_cause_and_translates_both_lines(self):
        text = '入力デバイスが見つかりません: Test device\nオーディオの更新ボタンを押して、デバイスを選び直してください。'
        for lang in ('ko_KR','en_US','zh_CN','zh_TW'):
            set_language(lang)
            with patch.object(self.w, 'isVisible', return_value=True), patch.object(type(self.app), 'platformName', return_value='windows'), patch('main_window.AppMessageDialog') as message:
                self.w._on_backend_error(text)
            displayed = tr(message.call_args.args[1])
            self.assertIn('Test device', displayed)
            self.assertNotIn('オーディオの更新ボタン', displayed)

    def test_info_alignment_and_scope_across_languages(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5); dialog.show()
        for dark in (False, True):
            set_dark(dark)
            for lang in range(dialog.language_combo.count()):
                dialog.language_combo.setCurrentIndex(lang); self.app.processEvents()
                left, right = dialog.contact_intro_column, dialog.contact_address_column
                self.assertLessEqual(abs(left.width()-right.width()), 1)
                card = right.parentWidget()
                self.assertLessEqual(abs(right.x() - (card.width()/2 + 12)), 2)
                self.assertLessEqual(dialog.brand_copyright.y()-dialog.brand_version.geometry().bottom(),6)
                self.assertFalse(dialog.licenses_browser.toPlainText().startswith(('위 표기는','上記表示')))
                self.assertIn('Studio Blackwhale',dialog.licenses_browser.toPlainText())
                output = Path(__import__('os').environ['TEMP']).parent/'review-previews'
                output.mkdir(exist_ok=True)
                dialog.grab().save(str(output/f'info-{lang}-{dark}.png'))
        self.w.on_language_changed(1, persist=False)
        self.w.resize(1100, 850)
        self.w.show(); self.app.processEvents()
        self.w.grab().save(str(output/'main.png'))


class IndexPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fanout.FanoutTests(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.e = self.fixture.engine
        self.e.settings = replace(self.e.settings, index_rate=0)
        self.e.sync_monitor = MagicMock()
        path = Path(__file__).resolve().parents[1]/'infer/lib/rtrvc.py'
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='RVC')
        cls.body = [n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in ('prepare_index_rate','apply_index_rate','change_index_rate')]
        self.read = MagicMock(return_value=SimpleNamespace(nprobe=1, ntotal=2, reconstruct_n=lambda *_: [1,2]))
        execns = {'read_faiss_index':self.read}
        exec(compile(ast.Module(body=[cls], type_ignores=[]), str(path),'exec'),execns)
        self.model = execns['RVC']()
        self.model.index_rate=0; self.model.index_path='test.index'
        self.model.index=self.model.big_npy=None
        self.model.adaptive_f0_runtime=None
        self.model.change_adaptive_residual_pitch=lambda _:None
        self.e.rvc=self.model

    def test_loading_happens_without_processing_lock_and_publishes_afterwards(self):
        index = self.read.return_value
        def read(_):
            acquired=[]
            def other():
                ok=self.e.processing_lock.acquire(blocking=False); acquired.append(ok)
                if ok: self.e.processing_lock.release()
            worker=threading.Thread(target=other); worker.start(); worker.join(2)
            self.assertEqual(acquired,[True])
            self.assertEqual(self.model.index_rate,0)
            self.assertIsNone(self.model.index)
            return index
        self.read.side_effect=read
        self.e.update_settings(replace(self.e.settings,index_rate=.3))
        self.assertEqual(self.model.index_rate,.3)
        self.assertEqual(self.model.big_npy,[1,2])
        self.assertEqual(index.nprobe,2)

    def test_failed_load_keeps_old_settings_and_model(self):
        before=self.e.settings
        self.read.side_effect=OSError('bad index')
        with self.assertRaises(OSError): self.e.update_settings(replace(before,index_rate=.3))
        self.assertIs(self.e.settings,before)
        self.assertEqual(self.model.index_rate,0)

    def test_replaced_model_discards_prepared_result(self):
        new=object(); index=self.read.return_value
        def read(_): self.e.rvc=new; return index
        self.read.side_effect=read
        before=self.e.settings
        self.e.update_settings(replace(before,index_rate=.3))
        self.assertIs(self.e.settings,before)
        self.assertIs(self.e.rvc,new)
        self.assertEqual(self.model.index_rate,0)

    def test_newer_settings_win_over_slow_preparation(self):
        latest=replace(self.e.settings,index_rate=0,threhold=-30)
        index=self.read.return_value
        def read(_): self.e.update_settings(latest); return index
        self.read.side_effect=read
        self.e.update_settings(replace(self.e.settings,index_rate=.3))
        self.assertEqual(self.e.settings.threhold,-30)
        self.assertEqual(self.model.index_rate,0)

    def test_stop_discards_inflight_preparation(self):
        index=self.read.return_value
        def read(_): self.e.stop(); return index
        self.read.side_effect=read
        before=self.e.settings
        self.e.update_settings(replace(before,index_rate=.3))
        self.assertIs(self.e.settings,before)
        self.assertEqual(self.model.index_rate,0)

    def test_lock_contention_counts_silent_input_samples(self):
        import numpy as np
        locked, release = threading.Event(), threading.Event()
        def hold():
            with self.e.processing_lock:
                locked.set(); release.wait(5)
        worker=threading.Thread(target=hold); worker.start()
        self.assertTrue(locked.wait(2))
        output=np.ones((16,2), dtype=np.float32)
        try:
            self.e.audio_callback(np.ones_like(output), output, 16, None, None)
        finally:
            release.set(); worker.join(2)
        self.assertEqual(self.e._processing_lock_misses,1)
        self.assertEqual(self.e._processing_lock_silence_samples,16)
        self.assertFalse(output.any())
