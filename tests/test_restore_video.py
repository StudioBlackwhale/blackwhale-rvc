"""Legacy and filtered video-format restores use the backed-up selection."""
import unittest

import test_file_mode as fixtures


class OfflineSwitchTests(unittest.TestCase):

    def test_restore_video_format_uses_backup_even_after_a_filtered_queue(self):
        fixtures.FileModeWindowTests.setUp(self)
        w = self.window
        self.assertTrue(w.enter_file_mode())
        w._populate_video_formats(('', 'mkv'), 'mkv')
        w.ui_state['file_converter'] = {'video_format': 'mp4'}
        w._restore_file_state()
        w._sync_file_settings_from_model()
        self.assertEqual(w.file_video_combo.currentData(), 'mp4')

    def test_restore_without_video_field_resets_to_audio_only(self):
        fixtures.FileModeWindowTests.setUp(self)
        w = self.window
        self.assertTrue(w.enter_file_mode())
        w._populate_video_formats(('', 'mkv'), 'mkv')
        w.ui_state.pop('file_converter', None)
        w._restore_file_state()
        w._sync_file_settings_from_model()
        self.assertEqual(w.file_video_combo.currentData(), '')
