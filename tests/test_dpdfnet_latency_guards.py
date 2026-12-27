import ast
import hashlib
import json
import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND_PATH = ROOT / "rvc_ui_layout_prototype" / "realtime_backend.py"
LEGACY_WORKER_PATH = ROOT / "tests" / "realtime_audio_worker.py"
FROZEN_MEASUREMENT_PATH = (
    ROOT / "docs" / "measurements" / "dpdfnet_pre_rvc_latency" / "measurement.json"
)
FROZEN_MEASUREMENT_SHA256 = (
    "ee5e85666890ad8881ef7f9b8a1d907287cdb1f8e8af6c14fc3336a65f0a23cc"
)


def _class_method(tree, class_name, method_name):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if item.name == method_name:
                        return item
    raise AssertionError(f"{class_name}.{method_name} not found")


class DpdfNetLatencyArchitectureGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = BACKEND_PATH.read_text(encoding="utf-8-sig")
        cls.tree = ast.parse(cls.source)

    def test_frozen_measurement_is_preserved(self):
        digest = hashlib.sha256(FROZEN_MEASUREMENT_PATH.read_bytes()).hexdigest()
        self.assertEqual(digest, FROZEN_MEASUREMENT_SHA256)
        measurement = json.loads(FROZEN_MEASUREMENT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(
            measurement["measured_pre_rvc_offsets"]["disabled"][
                "correlation_offset_samples"
            ],
            0,
        )
        self.assertEqual(
            measurement["measured_pre_rvc_offsets"]["enabled_after_fix"][
                "correlation_offset_samples"
            ],
            2879,
        )
        self.assertEqual(
            measurement["measured_pre_rvc_offsets"]["enabled_before_fix"][
                "correlation_offset_samples"
            ],
            79679,
        )

    def test_production_backend_cannot_reference_legacy_block_worker(self):
        forbidden = (
            "RealtimeAudioWorker",
            "realtime_audio_worker",
            "startup_blocks",
            "pipeline_latency_samples",
            "audio worker missed its realtime output deadline",
        )
        for token in forbidden:
            self.assertNotIn(token, self.source)

        imports = [
            node
            for node in ast.walk(self.tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        imported_modules = []
        for node in imports:
            if isinstance(node, ast.Import):
                imported_modules.extend(alias.name for alias in node.names)
            else:
                imported_modules.append(node.module or "")
        self.assertFalse(
            any("realtime_audio_worker" in name for name in imported_modules)
        )

    def test_callback_processes_dpdfnet_before_rvc_without_queue_exchange(self):
        callback = _class_method(
            self.tree, "HeadlessRealtimeEngine", "audio_callback"
        )
        calls = sorted(
            (
                node.lineno,
                node.func.attr,
            )
            for node in ast.walk(callback)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        )
        names = [name for _, name in calls]
        self.assertIn("_process_pre_rvc_audio", names)
        self.assertIn("_process_rvc_block", names)
        self.assertLess(
            next(line for line, name in calls if name == "_process_pre_rvc_audio"),
            next(line for line, name in calls if name == "_process_rvc_block"),
        )
        for forbidden_call in ("exchange", "submit", "read_into"):
            self.assertNotIn(forbidden_call, names)

    def test_dpdfnet_ui_delay_uses_only_enhancer_sample_latency(self):
        update_delay = _class_method(
            self.tree, "HeadlessRealtimeEngine", "_update_delay_time"
        )
        function_source = ast.get_source_segment(self.source, update_delay)
        self.assertIn("input_enhancer.latency_seconds", function_source)
        self.assertNotIn("block_frame", function_source)
        self.assertNotIn("audio_worker", function_source)
        self.assertNotIn("queue", function_source)

    def test_legacy_worker_has_an_explicit_production_ban(self):
        self.assertFalse(BACKEND_PATH.with_name(LEGACY_WORKER_PATH.name).exists())
        worker_tree = ast.parse(LEGACY_WORKER_PATH.read_text(encoding="utf-8"))
        marker = ast.get_docstring(worker_tree) or ""
        self.assertIn("does not import this module", marker)
        self.assertIn("must not be used", marker)


if __name__ == "__main__":
    unittest.main()
