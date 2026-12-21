"""Cache and device-selection boundaries. No live device or user settings."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from configs import compute_backend as cb
from infer.modules.onnx import vendor_ep, winml_session
from rvc_ui_layout_prototype import onnx_cache_control as cache


class CacheRootTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_missing_suffix_and_untrusted_paths(self):
        root = self.directory / "cache" / "winml"
        self.assertEqual(cache._checked_root(root), root)
        self.assertFalse(root.exists())
        (self.directory / "file").touch()
        for base in (Path("relative"), self.directory / "cache" / "..", self.directory / "file"):
            with self.subTest(base=base), self.assertRaises(OSError):
                cache._checked_root(base / "winml")

    @unittest.skipUnless(os.name == "nt", "Windows short aliases")
    def test_short_name_normalization_only_accepts_the_matching_long_name(self):
        import _winapi
        # Deterministic even on volumes with 8.3 name creation disabled.
        alias = self.directory / "CACHE~1"
        alias.mkdir()
        path = alias / "new" / "winml"
        expanded = self.directory / "Cache directory"
        final = expanded / "new" / "winml"
        with patch.object(Path, "resolve", return_value=final), \
                patch.object(_winapi, "GetLongPathName", return_value=str(expanded)) as expand:
            self.assertEqual(cache._checked_root(path), final)
            expand.assert_called_once_with(str(alias))
            expand.return_value = str(alias)
            with self.assertRaises(OSError):
                cache._checked_root(path)

    def test_junction_or_link_is_rejected_on_ancestors_and_cache_directory(self):
        target = self.directory / "target"
        target.mkdir()
        alias = self.directory / "winml"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(alias))
            self.addCleanup(alias.rmdir)
        else:
            alias.symlink_to(target, target_is_directory=True)
        for path in (alias, alias / "cache" / "winml"):
            with self.subTest(path=path), self.assertRaises(OSError):
                cache._checked_root(path)
        self.assertEqual(list(target.iterdir()), [])


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory())) / "new" / "settings"

    def test_failed_publish_preserves_previous_choice_and_removes_private_file(self):
        cb.save_preference(self.data, cb.DEFAULT_PREFERENCE)
        before = (self.data / cb.PREFERENCE_FILE).read_bytes()
        with patch.object(os, "replace", side_effect=PermissionError("busy")), self.assertRaises(PermissionError):
            cb.save_preference(self.data, cb.Preference(cb.CPU, None, False))
        self.assertEqual((self.data / cb.PREFERENCE_FILE).read_bytes(), before)
        self.assertEqual(list(self.data.glob("*.tmp")), [])

    def test_concurrent_writes_use_separate_files(self):
        barrier = threading.Barrier(2, timeout=5)
        dump = cb.json.dump
        pending = []

        def write(doc, stream, **kwargs):
            pending.append(stream.name)
            barrier.wait()
            return dump(doc, stream, **kwargs)

        choices = [cb.Preference(cb.CPU, None, False), cb.Preference(cb.CUDA, None, True)]
        with patch.object(cb.json, "dump", side_effect=write), ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda value: cb.save_preference(self.data, value), choices))
        self.assertEqual(len(set(pending)), 2)
        self.assertIn(cb.load_preference(self.data), choices)
        self.assertEqual(list(self.data.glob("*.tmp")), [])


class ComputeStateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(cb, "_pending_failure", None))
        cb.apply_environment(cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.CPU))

    def test_desktop_ignores_host_arguments_and_refuses_cached_blocked_device(self):
        from configs import config
        self.enterContext(patch.object(config.Config, "instance", None))
        self.enterContext(patch.object(config, "configure_cuda_graph", return_value=False))
        with patch.object(sys, "argv", ["app.py", "-platform", "offscreen", "--port", "not-a-port"]):
            settings = config.Config()
        self.assertEqual((settings.listen_port, settings.device), (7865, "cpu"))
        cb.block_compute("simulated device failure")
        with self.assertRaises(cb.ComputeUnavailableError):
            config.Config()

    def test_standalone_cli_still_validates_its_own_flags(self):
        from configs import config
        os.environ.pop(cb.ENV_BACKEND)
        self.enterContext(patch.object(config.Config, "instance", None))
        with patch.object(sys, "argv", ["tool.py", "--invalid-flag"]), \
                redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
            config.Config()
        self.assertEqual(exc.exception.code, 2)

    def test_concurrent_requests_share_one_initialization(self):
        from configs import config
        barrier = threading.Barrier(2, timeout=5)
        calls = []

        @config.singleton_variable
        def create():
            calls.append(True)
            time.sleep(0.025)
            return object()

        def request():
            barrier.wait()
            return create()

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(request) for _ in range(2)]
            self.assertIs(jobs[0].result(), jobs[1].result())
        self.assertEqual(len(calls), 1)

    def test_all_providers_failing_only_blocks_once(self):
        cards = [cb.Adapter("Radeon", cb.VENDOR_AMD, 10, False), cb.Adapter("Arc", cb.VENDOR_INTEL, 5, False)]
        selected = cb.Preference(cb.AUTO, {"name": "Radeon", "ordinal": 0}, False)
        cb.apply_environment(cb.StartupPlan(selected, cb.WINDOWS_ML, winml_device=0, probe_winml=True))
        with patch.object(cb, "enumerate_adapters", return_value=cards), \
                patch.object(winml_session, "device_info", side_effect=cb.ComputeUnavailableError("test")) as info, \
                self.assertLogs(cb.logger, "ERROR"):
            with self.assertRaises(cb.ComputeUnavailableError) as problem:
                cb.winml_device_id()
            cb.record_device_failure(problem.exception)
            failure = cb.take_failure()
            self.assertIn("Radeon", failure)
            self.assertIn("Arc", failure)
            with self.assertRaises(cb.ComputeUnavailableError):
                cb.winml_device_id()
            self.assertEqual(info.call_count, 2)
            self.assertIsNone(cb.take_failure())
        self.assertEqual(cb.actual_backend(), "unavailable")
        self.assertEqual(cb.active_backend(), cb.WINDOWS_ML)


class NativeAmdMetadataTests(unittest.TestCase):
    def test_normalized_architectures_from_bundled_provider(self):
        card = cb.Adapter("RX", cb.VENDOR_AMD, 10, False, 123)
        device = SimpleNamespace(type="GPU", vendor_id=card.vendor_id, device_id=1,
                                 metadata=dict(LUID="123", DxgiAdapterNumber="0", Description="RX"))
        ep = SimpleNamespace(ep_name=vendor_ep.AMD, device=device, ep_metadata={"hip_ordinal": "0"})
        ort = SimpleNamespace(OrtHardwareDeviceType=SimpleNamespace(GPU="GPU"), get_ep_devices=lambda: [ep])
        # The native provider strips target feature suffixes before publication.
        for arch in ("gfx1100", "gfx1101", "gfx1102", "gfx1103", "gfx1150", "gfx1151",
                     "gfx1152", "gfx1153", "gfx1170", "gfx1171", "gfx1200", "gfx1201"):
            with self.subTest(arch=arch):
                ep.ep_metadata["arch"] = arch
                meta, _, _ = vendor_ep._select(ort, card, 0, vendor_ep.AMD, "test")
                self.assertEqual(meta["arch"], arch)
        for malformed in ("gfx1100:xnack-", "gfx90a", "gfx"):
            ep.ep_metadata["arch"] = malformed
            with self.assertRaises(cb.ComputeUnavailableError):
                vendor_ep._select(ort, card, 0, vendor_ep.AMD, "test")


if __name__ == "__main__":
    unittest.main()
