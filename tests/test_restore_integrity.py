"""Exercise startup recovery without opening a real audio device or user settings."""
import ast
import json
from pathlib import Path
import tempfile
import unittest

from program_settings import recover_restore


class RestoreJournalIntegrityTests(unittest.TestCase):
    def test_broken_second_entry_preserves_both_originals_and_journal(self):
        for first in (None, '[]'):
            for second in ({}, {'state': {'base64': '!'}}, {'state': False}):
                with self.subTest(first=first, second=second), tempfile.TemporaryDirectory() as folder:
                    presets = Path(folder) / 'presets.json'
                    state = Path(folder) / 'ui_state.json'
                    journal = Path(folder) / 'settings-restore-journal.json'
                    originals = {
                        presets: b'[{"id":"kept"}]',
                        state: b'{"language":"ko_KR"}',
                        journal: json.dumps(dict(presets=first, **second)).encode(),
                    }
                    for path, data in originals.items():
                        path.write_bytes(data)
                    with self.assertRaises((ValueError, KeyError, TypeError)):
                        recover_restore(presets, state)
                    for path, data in originals.items():
                        self.assertEqual(path.read_bytes(), data)

    def test_oversized_backup_never_replaces_a_readable_file(self):
        from unittest.mock import patch
        from main_window import _atomic_write_json
        from backup_history import create_snapshot
        backup = dict(format='blackwhale-client-backup', version=1, presets=[], ui_state={'x': '한' * 80})
        with tempfile.TemporaryDirectory() as directory, patch('backup_history.LIMIT', 224):
            path = Path(directory) / 'copy.json'
            path.write_bytes(b'original')
            with self.assertRaises(ValueError):
                _atomic_write_json(path, backup)
            self.assertEqual(path.read_bytes(), b'original')
            with self.assertRaises(ValueError):
                create_snapshot(directory, backup, 'manual', _atomic_write_json)
            self.assertEqual(list(Path(directory).iterdir()), [path])


    def test_binary_and_legacy_journal_formats_are_still_supported(self):
        with tempfile.TemporaryDirectory() as folder:
            presets = Path(folder) / 'presets.json'
            state = Path(folder) / 'ui_state.json'
            journal = Path(folder) / 'settings-restore-journal.json'
            journal.write_text(json.dumps(dict(presets={'base64': 'AP8='}, state='{}')), encoding='utf-8')
            recover_restore(presets, state)
            self.assertFalse(journal.exists())
            self.assertEqual(presets.read_bytes(), b'\x00\xff')
            self.assertEqual(state.read_bytes(), b'{}')


class TimingModuleTests(unittest.TestCase):
    def test_application_uses_one_name_for_timing_and_monitor(self):
        package = Path(__file__).resolve().parents[1] / 'rvc_ui_layout_prototype'
        modules = {'realtime_timing', 'monitor_output'}
        for path in package.glob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, modules, path.name)
                elif isinstance(node, ast.Import):
                    self.assertFalse(modules.intersection(entry.name for entry in node.names), path.name)
