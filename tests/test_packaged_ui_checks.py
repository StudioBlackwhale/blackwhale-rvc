"""Release checks must reject missing samples instead of accepting an empty UI."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_ui_checks', ROOT / 'packaging' / 'ui_smoke_checks.py')
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


class PackagedSampleChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.samples = self.root / 'rvc_ui_layout_prototype' / 'samples'
        folder = self.samples / 'voice'
        folder.mkdir(parents=True)
        self.model, self.icon = folder / 'model.pth', folder / 'icon.png'
        self.model.write_bytes(b'fixture model, not a real voice')
        self.icon.write_bytes(b'fixture icon')
        self.entry = dict(id='voice1', folder='voice', model='model.pth', icon='icon.png',
                          sha256=checks.sha256(self.model))
        self.manifest = self.samples / 'samples.json'
        self.write_manifest()
        self.presets = [dict(id='sample-voice1', bundled='voice1', model_path=str(self.model),
                             icon_path=str(self.icon), index_path='', hotkey='')]

    def write_manifest(self):
        self.manifest.write_text(json.dumps(dict(version=1, samples=[self.entry])), encoding='utf-8')

    def verify(self):
        return checks.verify_bundled_presets(self.root, self.presets)

    def test_valid_sample_and_hashes(self):
        result = self.verify()
        self.assertTrue(result['sample_models_verified'])
        self.assertEqual(result['sample_ids'], ['voice1'])
        self.assertEqual(len(result['checked_files']), 3)

    def test_missing_model_is_failure_even_if_ui_list_is_empty(self):
        self.model.unlink()
        self.presets = []
        with self.assertRaises(FileNotFoundError): self.verify()

    def test_empty_ui_does_not_pass_with_present_sample(self):
        self.presets = []
        with self.assertRaises(ValueError): self.verify()

    def test_changed_model_bytes_fail(self):
        self.model.write_bytes(b'different')
        with self.assertRaisesRegex(ValueError, 'checksum'): self.verify()

    def test_missing_icon_fails_if_declared(self):
        self.icon.unlink()
        with self.assertRaises(FileNotFoundError): self.verify()

    def test_personal_presets_are_rejected(self):
        del self.presets[0]['bundled']
        with self.assertRaises(ValueError): self.verify()

    def test_duplicate_presets_are_rejected(self):
        self.presets *= 2
        with self.assertRaises(ValueError): self.verify()

    def test_wrong_model_path_is_rejected(self):
        self.presets[0]['model_path'] = str(self.root / 'personal.pth')
        with self.assertRaises(ValueError): self.verify()

    def test_invalid_or_empty_manifest_is_rejected(self):
        for contents in ('{}', '{"version":1,"samples":[]}', '{broken'):
            self.manifest.write_text(contents, encoding='utf-8')
            with self.assertRaises(ValueError): self.verify()

    def test_duplicate_manifest_id_is_rejected(self):
        self.manifest.write_text(json.dumps(dict(version=1, samples=[self.entry, self.entry])), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Duplicate'): self.verify()

    def test_path_traversal_is_rejected(self):
        for value in ('../outside', '..', '/absolute', 'C:drive', 'sub\\name'):
            self.entry['folder'] = value
            self.write_manifest()
            with self.assertRaises(ValueError): self.verify()
