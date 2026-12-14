import ast
import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _function(tree, class_name, function_name):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == function_name:
                    return item
    raise AssertionError(f"missing {class_name}.{function_name}")


def _call_names(node):
    names = []
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        if isinstance(item.func, ast.Name):
            names.append(item.func.id)
        elif isinstance(item.func, ast.Attribute):
            names.append(item.func.attr)
    return names


class PersonalPitchArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend_path = PROJECT_ROOT / "rvc_ui_layout_prototype" / "realtime_backend.py"
        cls.rtrvc_path = PROJECT_ROOT / "infer" / "lib" / "rtrvc.py"
        cls.backend_source = cls.backend_path.read_text(encoding="utf-8-sig")
        cls.rtrvc_source = cls.rtrvc_path.read_text(encoding="utf-8-sig")
        cls.backend_tree = ast.parse(cls.backend_source)
        cls.rtrvc_tree = ast.parse(cls.rtrvc_source)

    def test_audio_callback_has_no_profile_io_or_mapper_construction(self):
        callback = _function(self.backend_tree, "HeadlessRealtimeEngine", "audio_callback")
        forbidden = {
            "open",
            "read_text",
            "load_f0_profile",
            "F0Mapper",
            "AdaptiveF0Runtime",
            "_build_adaptive_f0_runtime",
            "sha256_file",
        }
        self.assertTrue(forbidden.isdisjoint(_call_names(callback)))

    def test_adapter_adds_no_worker_queue_or_audio_buffer(self):
        for relative in (
            "infer/prosody/profile.py",
            "infer/prosody/f0_mapper.py",
            "infer/prosody/runtime.py",
        ):
            source = (PROJECT_ROOT / relative).read_text(encoding="utf-8")
            tree = ast.parse(source)
            imported = {
                alias.name.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            imported.update(
                node.module.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            )
            self.assertTrue({"threading", "queue", "asyncio"}.isdisjoint(imported), relative)
            self.assertNotIn("RealtimeAudioWorker", source)
            self.assertNotIn("sounddevice", source)

    def test_realtime_backend_keeps_single_existing_audio_callback_chain(self):
        callback = _function(self.backend_tree, "HeadlessRealtimeEngine", "audio_callback")
        calls = _call_names(callback)
        self.assertEqual(calls.count("_process_pre_rvc_audio"), 1)
        self.assertEqual(calls.count("_process_rvc_block"), 1)
        self.assertNotIn("_build_adaptive_f0_runtime", calls)
        self.assertNotIn("RealtimeAudioWorker", self.backend_source)

    def test_rmvpe_mapper_does_not_enter_fcpe_or_pm_branches(self):
        get_f0 = _function(self.rtrvc_tree, "RVC", "get_f0")
        rmvpe_calls = [
            node
            for node in ast.walk(get_f0)
            if isinstance(node, ast.Attribute) and node.attr == "get_f0_rmvpe"
        ]
        self.assertEqual(len(rmvpe_calls), 1)
        fcpe = _function(self.rtrvc_tree, "RVC", "get_f0_fcpe")
        self.assertNotIn("map_numpy", _call_names(fcpe))


if __name__ == "__main__":
    unittest.main()
