import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rvc_ui_layout_prototype import app_environment as environment
from tools.development_setup import initialize


class DevelopmentIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'program'
        self.root.mkdir()
        self.data = self.base / 'dev-data'
        self.cache = self.base / 'dev-cache'
        self.original = self.base / 'original'
        self.original.mkdir()
        self.marker = self.root / environment.MARKER
        self.document = dict(version=1, channel='development', data_root=str(self.data), cache_root=str(self.cache))
        tempdir = tempfile.tempdir
        self.addCleanup(setattr, tempfile, 'tempdir', tempdir)
        env = patch.dict(os.environ, {'LOCALAPPDATA': str(self.base / 'localappdata')})
        env.start()
        self.addCleanup(env.stop)

    def mark(self, document=None):
        self.marker.write_text(json.dumps(document or self.document), encoding='utf-8')

    def source(self):
        presets = [dict(id='a', name='sample', model_path='models/a.pth', hotkey='Ctrl+Alt+1')]
        state = dict(program=dict(preload=True, auto_start=True, hotkeys_enabled=True, dark_mode=True),
                     parameters={'ピッチ': 12}, audio_output='unchanged', converting=True)
        for name, value in (('presets.json', presets), ('ui_state.json', state)):
            (self.original / name).write_text(json.dumps(value), encoding='utf-8')
        (self.original / 'backups').mkdir()
        (self.original / 'backups' / 'one.json').write_text('{"history": "original"}', encoding='utf-8')
        (self.original / 'logs').mkdir()
        (self.original / 'logs' / 'private.log').write_text('not copied', encoding='utf-8')

    def test_without_marker_uses_unchanged_release_data_and_identity(self):
        profile = environment.load_profile(self.root)
        self.assertFalse(profile.development)
        self.assertEqual(profile.app_id, 'NewRVCv2.RealtimeClient.Custom')
        self.assertEqual(profile.data_directory(self.root), self.base / 'localappdata' / environment.LEGACY_DATA_NAME)

    def test_dev_identity_and_storage_are_distinct(self):
        self.mark()
        profile = environment.load_profile(self.root)
        self.assertTrue(profile.development)
        self.assertEqual(profile.data_directory(self.root), self.data)
        self.assertIn('[DEV]', profile.name)
        self.assertNotEqual(profile.app_id, environment.InstallationProfile().app_id)
        self.assertFalse((self.base / 'localappdata').exists())

    def test_unwritable_development_data_never_falls_back(self):
        self.mark()
        profile = environment.load_profile(self.root)
        with patch.object(environment, '_writable', side_effect=OSError('offline')) as write:
            with self.assertRaises(OSError):
                profile.data_directory(self.root)
            self.assertEqual(write.call_args_list[0].args, (self.data,))
            self.assertEqual(write.call_count, 1)

    def test_bad_marker_is_not_interpreted_as_release(self):
        for value in ({'channel': 'release'}, [], dict(self.document, version=2),
                      dict(self.document, data_root='relative'), dict(self.document, data_root=str(self.root))):
            self.marker.write_text(json.dumps(value), encoding='utf-8')
            with self.subTest(value=value), self.assertRaises(ValueError):
                environment.load_profile(self.root)

    def test_overlap_with_release_cache_or_program_is_refused(self):
        release = self.base / 'localappdata' / environment.LEGACY_DATA_NAME
        for path in (release, release / 'subdir', release.parent, self.cache, self.root / 'data'):
            self.mark(dict(self.document, data_root=str(path)))
            with self.subTest(path=path), self.assertRaises(ValueError):
                environment.load_profile(self.root)

    def test_dev_executable_without_marker_fails_closed(self):
        with patch.object(environment.sys, 'executable', str(self.root / 'BlackwhaleRVC-Dev.exe')):
            with self.assertRaises(RuntimeError):
                environment.load_profile(self.root)

    def test_inherited_environment_cannot_turn_release_into_dev(self):
        with patch.dict(os.environ, {'RVC_CHANNEL': 'development', 'RVC_DATA_DIR': str(self.data)}):
            self.assertFalse(environment.load_profile(self.root).development)

    def test_cache_overrides_are_process_local_and_do_not_replace_appdata(self):
        original_local = os.environ['LOCALAPPDATA']
        self.mark()
        profile = environment.load_profile(self.root)
        profile.configure_cache()
        for name in ('TEMP', 'TMP', 'TORCH_HOME', 'HF_HOME', 'HF_HUB_CACHE', 'NUMBA_CACHE_DIR', 'CUDA_CACHE_PATH'):
            self.assertIn(self.cache, Path(os.environ[name]).parents)
        self.assertEqual(os.environ['LOCALAPPDATA'], original_local)
        self.assertEqual(Path(tempfile.gettempdir()), self.cache / 'temp')

    def test_explicit_migration_preserves_original_and_copies_backups(self):
        self.source()
        before = {p: p.read_bytes() for p in self.original.rglob('*') if p.is_file()}
        result = initialize(self.root, self.original, self.data, self.cache)
        self.assertEqual(result['models'], 1)
        self.assertEqual(result['copied_backup_files'], 1)
        self.assertTrue(environment.load_profile(self.root).development)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual((self.data / 'backups' / 'one.json').read_bytes(), (self.original / 'backups' / 'one.json').read_bytes())
        self.assertFalse((self.data / 'logs').exists())
        state = json.loads((self.data / 'ui_state.json').read_text())
        self.assertEqual(state['parameters'], {'ピッチ': 12})
        self.assertEqual(state['audio_output'], 'unchanged')
        self.assertTrue(state['program']['dark_mode'])
        for key in ('auto_start', 'preload', 'hotkeys_enabled'):
            self.assertFalse(state['program'][key])
        presets = json.loads((self.data / 'presets.json').read_text())
        self.assertEqual(presets[0]['model_path'], str(self.root / 'models' / 'a.pth'))
        self.assertEqual(presets[0]['hotkey'], 'Ctrl+Alt+1')
        with self.assertRaises(FileExistsError):
            initialize(self.root, self.original, self.data, self.cache)

    def test_pending_restore_refuses_migration(self):
        self.source()
        (self.original / 'settings-restore-journal.json').write_text('{}')
        with self.assertRaises(RuntimeError):
            initialize(self.root, self.original, self.data, self.cache)
        self.assertFalse(self.data.exists())
        self.assertFalse(self.marker.exists())

    def test_invalid_original_is_never_replaced_with_defaults(self):
        self.source()
        (self.original / 'ui_state.json').write_text('broken')
        with self.assertRaises(ValueError):
            initialize(self.root, self.original, self.data, self.cache)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.data.exists())
