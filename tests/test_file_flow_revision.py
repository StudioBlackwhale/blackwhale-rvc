import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt, QMimeData, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QStyle, QStyleOptionComboBox

import test_model_settings as fixtures
from file_media import MediaInfo, Inspection, audio_formats, container_audio_formats
from file_mode import PATH_ROLE, STATUS_ROLE
from theme_manager import set_dark
from ui_i18n import set_language


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.resize(1020, 820)
        self.app.processEvents()

    def enter(self):
        self.w.enter_file_mode()
        self.app.processEvents()
        return self.w

    def video(self, suffix='.mp4'):
        w = self.w
        path = str(Path(self.fixture.root) / ('video' + suffix))
        Path(path).touch()
        with patch.object(w.file_preflight, 'request'):
            w.add_files([path])
        w._file_inspections[path] = Inspection(MediaInfo(path, (0, 0), (), ('h264',), 1), 0)
        return path

    def test_layout_and_order_three_languages_both_themes(self):
        w = self.enter()
        self.assertFalse(hasattr(w, 'file_performance_frame'))
        self.assertFalse(hasattr(w, 'file_check_button'))
        self.assertIs(w._file_row('子音・息の保護').parentWidget(), w.file_general_frame)
        self.assertIs(w._file_row('音高の平滑化').parentWidget(), w.file_general_frame)
        folder = Path(os.environ['TEMP']).parent / 'previews'
        folder.mkdir(exist_ok=True)
        for language in (0, 1, 2):
            w.language_combo.setCurrentIndex(language)
            for width in (1020, 1180):
                w.resize(width, 820)
                self.app.processEvents()
                ordered = (w.file_list, w.file_add_button,
                           w.file_video_combo, w.file_format_combo, w.file_rate_combo, w.file_export_field)
                previous_bottom = 0
                for item in ordered:
                    top = item.mapTo(w.file_card_frame, QPoint()).y()
                    self.assertGreaterEqual(top, previous_bottom)
                    previous_bottom = top + item.height()
                    self.assertTrue(w.file_card_frame.rect().contains(
                        item.mapTo(w.file_card_frame, item.rect().bottomRight())))
                for row in w._file_rows():
                    self.assertTrue(w.file_general_frame.rect().contains(row.geometry()))
                for dark in (False, True):
                    set_dark(dark)
                    self.app.processEvents()
                    w.grab().save(str(folder / f'files-{language}-{width}-{dark}.png'))
        self.assertFalse(w.file_progress_bar.isVisible())

    def test_empty_click_and_local_drop_rejects_network_and_folders(self):
        w = self.enter()
        with patch.object(w, 'add_files') as add, patch('file_mode.QFileDialog.getOpenFileNames', return_value=([], '')) as picker:
            QTest.mouseClick(w.file_list.viewport(), Qt.LeftButton, pos=QPoint(20, 20))
            picker.assert_called_once()
        path = Path(self.fixture.root) / 'audio.wav'
        path.touch()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)), QUrl.fromLocalFile(str(path.parent)), QUrl('https://example.com/a.wav')])
        enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        w.file_list.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())
        event = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        with patch.object(w.file_preflight, 'request'):
            w.file_list.dropEvent(event)
        self.assertEqual([Path(p) for p in w._file_paths()], [path])
        w.file_list.editable = False
        other = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        w.file_list.dragEnterEvent(other)
        self.assertFalse(other.isAccepted())

    def test_formats_follow_container_and_restore_full_list_for_audio_only(self):
        w = self.enter()
        self.assertFalse(w.file_video_combo.isEnabled())
        self.video()
        with patch.object(w.file_preflight, 'request'):
            for video, expected, excluded in (('WebM', 'opus', 'wav'), ('MP4', 'm4a', 'wav'), ('MKV', 'flac', '')):
                w.file_video_combo.setCurrentText(video)
                w._sync_file_controls()
                self.assertTrue(w.file_video_combo.isEnabled())
                keys = [w.file_format_combo.itemData(i) for i in range(w.file_format_combo.count())]
                self.assertIn(expected, keys)
                self.assertNotIn(excluded, keys)
                self.assertIn(w._file_output_format(), keys)
            w.on_clear_files_clicked()
            w._sync_file_controls()
            self.assertFalse(w.file_video_combo.isEnabled())
            self.assertEqual(w._file_video_format(), '')
            self.assertEqual(w.file_format_combo.count(), len(audio_formats()))

    def test_inspection_discovers_video_and_revalidates_selected_container(self):
        w = self.enter()
        w.file_video_combo.setCurrentText('MP4')
        path = self.video()
        with patch.object(w.file_preflight, 'request') as request:
            w._file_preflight_settled()
            self.assertEqual(request.call_args.kwargs['video_format'], 'mp4')
            self.assertNotEqual(request.call_args.kwargs['audio_key'], 'wav')
            request.reset_mock()
            w._file_preflight_settled()
            request.assert_not_called()
            w._file_mode = False
            w._file_requested_video_format = ''
            w._file_preflight_settled()
            request.assert_not_called()

    def test_saved_video_preference_survives_empty_list(self):
        w = self.enter()
        w.file_video_combo.setCurrentText('MP4')
        w._store_file_state()
        self.assertEqual(w.ui_state['file_converter']['video_format'], 'mp4')
        other = self.fixture.create_window()
        other.enter_file_mode()
        self.assertEqual(other.file_video_combo.currentText(), 'MP4')
        self.assertEqual(other._file_video_format(), '')

    def test_original_video_formats_use_common_audio_choices(self):
        w = self.enter()
        with patch.object(w.file_preflight, 'request'):
            self.video('.mp4')
            self.video('.webm')
            w.file_video_combo.setCurrentIndex(1)
        expected = ({spec.key for spec in container_audio_formats('mp4')}
                    & {spec.key for spec in container_audio_formats('webm')})
        self.assertEqual({w.file_format_combo.itemData(i) for i in range(w.file_format_combo.count())}, expected)

    def test_progress_hidden_until_running_check_only_for_complete_success(self):
        w = self.enter()
        self.assertFalse(w.file_progress_bar.isVisible())
        w._file_results = {'done': 1, 'failed': 0, 'total': 1}
        w._file_last = 'finished'
        w._render_file_status()
        self.assertTrue(w.footer_status_label.text().startswith('\u2713'))
        self.assertFalse(w.file_progress_bar.isVisible())
        w.language_combo.setCurrentIndex(1)
        self.assertIn('변환 완료', w.footer_status_label.text())
        for last, failed in (('cancelled', 0), ('failed', 0), ('finished', 1)):
            w._file_last = last
            w._file_results['failed'] = failed
            w._render_file_status()
            self.assertFalse(w.footer_status_label.text().startswith('\u2713'))
        w._file_current = 0
        with patch.object(type(w.file_conversion), 'is_running', new_callable=lambda: property(lambda _: True)):
            w._render_file_status()
            self.assertTrue(w.file_progress_bar.isVisible())
            self.assertFalse(w.file_list.editable)
            self.assertEqual(w.add_files([]), 0)

    def test_algorithm_fits_longest_and_aligns_numeric_fields(self):
        w = self.w
        for width in (1020, 1440):
            w.resize(width, 820)
            self.app.processEvents()
            combo = w.algorithm_combo
            option = QStyleOptionComboBox()
            combo.initStyleOption(option)
            rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
            longest = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            self.assertGreaterEqual(rect.width(), longest)
            self.assertLessEqual(rect.width(), longest + 2)
            row = next(row for row in w._model_slider_rows() if row.title == 'ピッチ')
            right = row.value_box.mapTo(w.general_card_frame, row.value_box.rect().topRight()).x()
            self.assertAlmostEqual(combo.geometry().right(), right, delta=1)

    def test_mini_icon_recolors_and_idle_is_centered_in_remaining_space(self):
        w = self.w
        light = w.title_bar.mini_button.icon().pixmap(16, 16).toImage()
        set_dark(True)
        self.app.processEvents()
        dark = w.title_bar.mini_button.icon().pixmap(16, 16).toImage()
        self.assertNotEqual(light, dark)
        w._on_dpdfnet_status_changed('initialized')
        self.app.processEvents()
        # Idle status sits in the value column, under the noise gate's value box
        # (test_noise_status_position covers every language and width).
        status, box = w.dpdfnet_status_label, w.noise_gate_row.value_box
        center = lambda item: item.mapTo(w, QPoint(item.width() // 2, 0)).x()
        self.assertLessEqual(abs(center(status) - center(box)), 1)


class ContainerTests(unittest.TestCase):
    def test_bundled_muxer_filters_and_caches(self):
        webm = {spec.key for spec in container_audio_formats('webm')}
        self.assertIn('opus', webm)
        self.assertNotIn('wav', webm)
        mp4 = {spec.key for spec in container_audio_formats('mp4')}
        self.assertIn('m4a', mp4)
        self.assertNotIn('wav', mp4)
        self.assertIs(container_audio_formats('mp4'), container_audio_formats('mp4'))
