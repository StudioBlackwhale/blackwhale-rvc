"""Optional pronunciation and pitch processing start disabled in every mode."""
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from file_conversion import FILE_PERFORMANCE_ROWS, FileSettings, protect_to_strength
from model_management import initial_snapshot


class OptionalDefaultsTests(unittest.TestCase):
    def test_conversion_defaults_are_off(self):
        self.assertEqual(protect_to_strength(FileSettings.__dataclass_fields__['protect'].default), 0)
        self.assertEqual(FileSettings.__dataclass_fields__['filter_radius'].default, 0)
        defaults = {row[0]: row[5] for row in FILE_PERFORMANCE_ROWS}
        self.assertEqual(defaults['子音・息の保護'], 0)
        self.assertEqual(defaults['音高の平滑化'], 0)

    def test_new_model_snapshots_are_off(self):
        for mode in ('settings', 'file_settings'):
            values = initial_snapshot({}, mode)['values']['parameters']
            self.assertEqual(values['子音・息の保護'], 0)
            if mode == 'file_settings':
                self.assertEqual(values['音高の平滑化'], 0)

    def test_missing_and_invalid_shared_file_values_restore_off(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        window = fixture.window
        window.enter_file_mode()
        self.addCleanup(window.shutdown_file_conversion)
        for saved in ({}, {'protect': 'invalid', 'filter_radius': 'invalid'}):
            with patch.object(window, '_file_saved_state', return_value=saved):
                window._restore_file_state()
            self.assertEqual(window._file_row('子音・息の保護').value_box.value(), 0)
            self.assertEqual(window._file_row('音高の平滑化').value_box.value(), 0)
