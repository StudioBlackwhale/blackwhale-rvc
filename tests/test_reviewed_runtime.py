"""The build guard covers shipped notices, the runtime snapshot and stale binary copies."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import hashlib

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_reviewed_runtime", ROOT/"packaging/verify_reviewed_runtime.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


class ReviewTests(unittest.TestCase):
    def test_release_texts_match(self):
        review.verify(ROOT, notices_only=True)
        self.assertEqual((ROOT/'COPYRIGHT-NOTICE.txt').read_bytes(),
                         (ROOT/'packaging/COPYRIGHT-NOTICE.txt').read_bytes())

    def test_tampered_notice_and_extra_library_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(review, 'HERE', Path(tmp)):
            root = Path(tmp)
            path = root/'licenses/terms'
            path.parent.mkdir()
            path.write_bytes(b'changes')
            spec = {'files': {'licenses/terms': hashlib.sha256(b'ok').hexdigest()}}
            (root/'reviewed-runtime.json').write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, 'licenses/terms'):
                review.verify(root, notices_only=True)
            path.write_bytes(b'ok')
            lib = root/review.SITE/'av.libs'
            lib.mkdir(parents=True)
            (lib/'libx264.dll').touch()
            with self.assertRaisesRegex(ValueError, 'FFmpeg'):
                review.verify(root)

    def test_locked_av_and_tools(self):
        for name in ['runtime-314.lock', 'runtime-314-chatterbox.lock']:
            text = (ROOT/'packaging'/name).read_text(encoding='utf-8')
            self.assertIn('av==' + review.AV_VERSION + ' --hash=sha256:', text)
        for item in ['prepare_qt_runtime.py','trim_cuda_runtime.py']:
            self.assertTrue((ROOT/'packaging'/item).is_file())
