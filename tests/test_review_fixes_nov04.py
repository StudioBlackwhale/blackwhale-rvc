import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "rvc_ui_layout_prototype"), str(ROOT)]

from model_settings import (  # noqa: E402
    GENERAL_PARAMETER_ROWS, PERFORMANCE_PARAMETER_ROWS, factory_parameters, factory_settings, max_processes)
from settings_transfer import decode_transfer, encode_transfer  # noqa: E402
from program_settings import _replace_bytes  # noqa: E402


class PartialImportTests(unittest.TestCase):
    def document_without(self, *parameters, top=()):
        document = encode_transfer(factory_settings())
        values = document["settings"]["values"]
        for name in parameters:
            del values["parameters"][name]
        for name in top:
            del values[name]
        return document

    def test_strict_decode_still_requires_every_key(self):
        with self.assertRaises(ValueError):
            decode_transfer(self.document_without("ピッチ"))

    def test_partial_decode_omits_missing_keys_for_the_caller_to_keep(self):
        values = decode_transfer(self.document_without("ピッチ", top=("vocoder",)), partial=True)["values"]
        self.assertNotIn("ピッチ", values["parameters"])
        self.assertNotIn("vocoder", values)
        self.assertIn("ノイズゲート", values["parameters"])

    def test_partial_decode_rejects_unknown_and_invalid_values(self):
        doc = self.document_without(top=("parameters",))
        doc["settings"]["values"] = {"algorithm": "harvest"}
        self.assertEqual(decode_transfer(doc, partial=True)["values"], {"algorithm": "harvest"})
        for bad in (None, [], "invalid"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                doc["settings"]["values"]["parameters"] = bad
                decode_transfer(doc, partial=True)
        unknown = self.document_without()
        unknown["settings"]["values"]["parameters"]["unknown"] = 1
        with self.assertRaises(ValueError):
            decode_transfer(unknown, partial=True)
        invalid = self.document_without()
        invalid["settings"]["values"]["parameters"]["ピッチ"] = "high"
        with self.assertRaises(ValueError):
            decode_transfer(invalid, partial=True)


class SharedDefaultsTests(unittest.TestCase):
    def test_factory_parameters_come_from_the_slider_rows(self):
        rows = {row[0]: row for row in GENERAL_PARAMETER_ROWS + PERFORMANCE_PARAMETER_ROWS}
        self.assertEqual(factory_parameters(), {name: row[5] for name, row in rows.items()})
        self.assertEqual(factory_settings()["parameters"], factory_parameters())

    def test_process_slider_never_exceeds_what_the_backend_uses(self):
        row = next(row for row in PERFORMANCE_PARAMETER_ROWS if row[0] == "プロセス数")
        self.assertEqual(row[3], max_processes())
        self.assertLessEqual(max_processes(), min(os.cpu_count() or 1, 8))
        self.assertLessEqual(row[5], row[3])


class DurableWriteTests(unittest.TestCase):
    def test_replace_bytes_writes_content_and_leaves_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "state.json"
            _replace_bytes(target, json.dumps({"a": 1}).encode("utf-8"))
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1})
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["state.json"])


if __name__ == "__main__":
    unittest.main()
