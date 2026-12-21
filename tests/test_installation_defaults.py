import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rvc_ui_layout_prototype.installation_defaults import apply_language, seed_language, LANGUAGES


class InstallationDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'user' / 'ui_state.json'

    def test_all_supported_languages(self):
        for language in LANGUAGES:
            apply_language(self.state, language, True)
            self.assertEqual(json.loads(self.state.read_text('utf-8'))['language'], language)

    def test_preserve_models_devices_and_volume(self):
        before = {'language': 'ja_JP', 'audio_input': 'AG06', 'selected_model_id': 'abc', 'volume': .8, 'nested': {'x': [1,2]}}
        self.state.parent.mkdir()
        self.state.write_text(json.dumps(before), encoding='utf-8')
        apply_language(self.state, 'ko_KR', True)
        after = json.loads(self.state.read_text('utf-8'))
        after['language'] = before['language']
        self.assertEqual(before, after)
        recovery = list((self.state.parent / 'backups').glob('before-install-language-*.json'))
        self.assertEqual(json.loads(recovery[0].read_text('utf-8')), before)

    def test_seed_only_new_user(self):
        (self.root / 'install-language.json').write_text('{"language":"zh_TW"}', encoding='utf-8')
        self.assertTrue(seed_language(self.root, self.state))
        apply_language(self.state, 'ko_KR', True)
        self.assertFalse(seed_language(self.root, self.state))
        self.assertEqual(json.loads(self.state.read_text('utf-8'))['language'], 'ko_KR')

    def test_non_object_or_malformed_language_cannot_interrupt_startup(self):
        marker = self.root / 'install-language.json'
        for body in ('null', '[]', '{"language":[]}', '{"language":{}}'):
            with self.subTest(body=body):
                marker.write_text(body, encoding="utf-8")
                with self.assertRaises(ValueError):
                    seed_language(self.root, self.state)
                self.assertFalse(self.state.exists())

    def test_bom_state_and_invalid_old_language(self):
        self.state.parent.mkdir()
        self.state.write_text('{"language":[],"volume":0.61}', encoding="utf-8-sig")
        (self.root / 'install-language.json').write_text('{"language":"ko_KR"}', encoding="utf-8-sig")
        self.assertTrue(seed_language(self.root, self.state))
        self.assertEqual(json.loads(self.state.read_bytes()), {"language":"ko_KR", "volume":0.61})

    def test_missing_marker_no_change(self):
        self.assertFalse(seed_language(self.root, self.state))
        self.assertFalse(self.state.exists())

    def test_bad_json_preserved(self):
        self.state.parent.mkdir()
        self.state.write_bytes(b'broken')
        with self.assertRaises(ValueError): apply_language(self.state, 'ko_KR', True)
        self.assertEqual(self.state.read_bytes(), b'broken')

    def test_invalid_language_preserved(self):
        with self.assertRaises(ValueError): apply_language(self.state, '../oops', True)
        self.assertFalse(self.state.exists())

    def test_repeated_language_no_backups(self):
        apply_language(self.state, 'en_US', True)
        self.assertFalse(apply_language(self.state, 'en_US', True))
        self.assertFalse((self.state.parent / 'backups').exists())

    def test_config_loading_and_fp32_never_write_installation(self):
        source = Path(__file__).resolve().parents[1] / 'configs' / 'config.py'
        tree = ast.parse(source.read_text('utf-8-sig'))
        config = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Config')
        methods = [n for n in config.body if isinstance(n, ast.FunctionDef) and n.name in ('load_config_json', 'use_fp32_config')]
        namespace = {'Path': Path, '__file__': str(source), 'json': json, 'version_config_list': ['v1/32k.json','v1/40k.json','v1/48k.json','v2/48k.json','v2/32k.json']}
        import logging
        namespace['logger'] = logging.getLogger(__name__)
        for n in methods:
            n.decorator_list = []
            exec(compile(ast.Module(body=[n], type_ignores=[]), str(source), 'exec'), namespace)
        from types import SimpleNamespace
        values = namespace['load_config_json']()
        instance = SimpleNamespace(json_config=values)
        with patch('builtins.open', side_effect=AssertionError('Disk write is forbidden')):
            namespace['use_fp32_config'](instance)
        self.assertTrue(all(not v['train']['fp16_run'] for v in values.values()))
