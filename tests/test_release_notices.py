import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest


render = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "stage_notices.py"))["render"]


class ReleaseNotices(unittest.TestCase):
    def test_both_variants_validate_actual_sample_before_announcing_it(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "docs").mkdir()
            base = root / "rvc_ui_layout_prototype" / "samples"
            folder = base / "tsukuyomi"
            folder.mkdir(parents=True)
            entry = dict(id="tsukuyomi-normal1", folder=folder.name, icon="icon.png", model="voice.pth",
                         sha256=hashlib.sha256(b"test").hexdigest())
            (base / "samples.json").write_text(json.dumps(dict(samples=[entry])), encoding="utf8")
            for name in ("icon.png", "ReadMe.txt", "利用規約.txt", "voice.pth"):
                (folder / name).write_bytes(b"test")
            render(root)
            ko = root / "README-KO.txt"
            en = root / "docs" / "INSTALL-NOTICE.txt"
            self.assertIn("본체에는 Chatterbox가 없습니다", ko.read_text(encoding="utf8"))
            self.assertIn("matching Chatterbox add-on", en.read_text(encoding="utf8"))
            (root / "assets" / "chatterbox").mkdir(parents=True)
            render(root)
            self.assertIn("다국어 모델이 포함", ko.read_text(encoding="utf8"))
            self.assertIn("Multilingual v3 is included", en.read_text(encoding="utf8"))
            (folder / "voice.pth").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                render(root)
            (folder / "voice.pth").write_bytes(b"test")
            (folder / "利用規約.txt").unlink()
            with self.assertRaises(ValueError):
                render(root)
