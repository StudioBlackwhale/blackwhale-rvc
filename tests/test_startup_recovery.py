"""Unreadable startup data must enter recovery before migration, Qt or autosave."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import main_window as ui
from configs import compute_backend


class StartupDocuments(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = self.root / 'current.json'
        self.old = self.root / 'legacy.json'
        protected = patch.dict(ui._BLOCKED_SETTINGS, {}, clear=True)
        protected.start()
        self.addCleanup(protected.stop)

    def check_protected(self, document, default, *, legacy=False):
        ui._BLOCKED_SETTINGS.clear()
        original = json.dumps(document, ensure_ascii=False).encode('utf-8') if not isinstance(document, bytes) else document
        source = self.old if legacy else self.target
        source.write_bytes(original)
        with patch.object(ui, 'PROFILE', development=False):
            self.assertEqual(ui._load_json_with_migration(self.target, self.old, default), default)
        self.assertEqual(source.read_bytes(), original)
        backup = ui._BLOCKED_SETTINGS[self.target.resolve()][1]
        self.assertEqual(backup.read_bytes(), original)
        with self.assertRaises(OSError):
            ui._atomic_write_json(self.target, default)
        self.assertEqual(source.read_bytes(), original)
        if legacy:
            self.assertFalse(self.target.exists())

    def test_device_and_algorithm_objects_do_not_reach_qt(self):
        for key in ('audio_host', 'audio_input', 'audio_output', 'audio_monitor',
                    'audio_monitor_host', 'algorithm'):
            with self.subTest(key=key):
                self.check_protected({key: ['broken']}, {})

    def test_invalid_parameters_and_nonfinite_numbers_do_not_reach_sliders(self):
        for value in ('unknown', None, {}, float('nan'), float('inf'), 10**360):
            with self.subTest(value=value):
                self.check_protected({'parameters': {'ピッチ': value}}, {})
        self.check_protected({'parameters': {'声の太さ': 'unknown'}}, {})
        self.check_protected({'adaptive_f0_center_strength': 10**360}, {})

    def test_invalid_preset_ids_and_card_metadata_are_protected_as_a_group(self):
        good = {'id': 'a', 'name': 'A'}
        for bad in ({}, {'id': ' '}, {'id': ['a']}, {'id': 'a'},
                    *({'id': 'b', key: ['x']} for key in ('name', 'icon_path', 'model_path', 'index_path'))):
            with self.subTest(bad=bad):
                self.check_protected([good, bad], [])

    def test_invalid_legacy_document_is_not_migrated(self):
        self.check_protected({'audio_host': {'name': 'MME'}}, {}, legacy=True)

    def test_older_numeric_strings_and_unknown_settings_survive_migration(self):
        original = {'parameters': {'ピッチ': '12', '声の太さ': '0.25', 'future': {}},
                    'audio_host': 'MME', 'future': ['value']}
        self.old.write_text(json.dumps(original), encoding='utf-8')
        with patch.object(ui, 'PROFILE', development=False):
            self.assertEqual(ui._load_json_with_migration(self.target, self.old, {}), original)
        self.assertEqual(json.loads(self.target.read_bytes()), original)
        self.assertFalse(ui._BLOCKED_SETTINGS)

    def test_invalid_legacy_audio_defaults_are_ignored_without_writes(self):
        for bad in ({'pitch': 'unknown'}, {'f0method': ['rmvpe']},
                    {'timing_version': 2, 'fade_time': {}}, {'index_rate': float('nan')}):
            with self.subTest(bad=bad), patch.object(ui, 'PROFILE', development=False), \
                    patch.object(Path, 'exists', return_value=True), \
                    patch.object(Path, 'read_text', return_value=json.dumps(bad)):
                self.assertEqual(ui.MainWindow._load_legacy_ui_state(None), {})

    @patch.object(json, 'loads', side_effect=RecursionError)
    def test_excessive_nesting_never_escapes_settings_readers(self, _loads):
        invalid = b'[' * 2048 + b']' * 2048
        self.check_protected(invalid, {})
        target = self.root / compute_backend.PREFERENCE_FILE
        target.write_bytes(invalid)
        self.assertEqual(compute_backend.load_preference(self.root), compute_backend.DEFAULT_PREFERENCE)
        self.assertEqual(target.read_bytes(), invalid)
