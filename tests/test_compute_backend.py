"""[BETA] Processing backend choice: saved preference, runtime selection, device picking.

Pure logic only; no GPU, no torch and no DirectML are needed (or used) here.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from configs import compute_backend as cb  # noqa: E402

A = cb.Adapter
GB = 1 << 30
NVIDIA = A("NVIDIA GeForce RTX 4070", cb.VENDOR_NVIDIA, 12 * GB, False)
RADEON = A("AMD Radeon RX 7800 XT", cb.VENDOR_AMD, 16 * GB, False)
INTEL = A("Intel(R) UHD Graphics 770", cb.VENDOR_INTEL, 128 << 20, False)
SOFTWARE = A("Microsoft Basic Render Driver", 0x1414, 0, True)


class Folders(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "app"
        self.data = Path(self.temp.name) / "data"
        self.root.mkdir()
        self.data.mkdir()

    def install_dml_runtime(self):
        (self.root / cb.DML_RUNTIME).mkdir()
        (self.root / cb.DML_RUNTIME / "python39.dll").touch()

    def save(self, mode=cb.AUTO, gpu=None, force_fp32=False):
        cb.save_preference(self.data, cb.Preference(mode, gpu, force_fp32))


class SavedChoice(Folders):
    def test_missing_or_broken_file_is_the_default(self):
        self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)
        (self.data / cb.PREFERENCE_FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)

    def test_round_trip_and_field_validation(self):
        gpu = {"name": "AMD Radeon RX 7800 XT", "ordinal": 1}
        self.save(cb.DIRECTML, gpu, True)
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.DIRECTML, gpu, True))
        self.assertFalse((self.data / (cb.PREFERENCE_FILE + ".tmp")).exists())
        for document, expected in (
            ({"mode": "vulkan", "gpu": "x", "force_fp32": "yes"}, cb.DEFAULT_PREFERENCE),
            ({"mode": "cpu", "gpu": {"name": "  "}}, cb.Preference(cb.CPU, None, False)),
            ({"mode": "cuda", "gpu": {"name": "A", "ordinal": -3}}, cb.Preference(cb.CUDA, {"name": "A", "ordinal": 0}, False)),
            ([], cb.DEFAULT_PREFERENCE),
        ):
            with self.subTest(document=document):
                self.assertEqual(cb.preference(document), expected)


class BackendForThisMachine(unittest.TestCase):
    def test_explicit_gpu_choices_never_silently_turn_into_cpu(self):
        for mode in (cb.CUDA, cb.DIRECTML):
            for adapters in ([], [RADEON], [NVIDIA], [INTEL, RADEON]):
                self.assertEqual(cb.resolve_backend(mode, adapters, False), mode)
        self.assertEqual(cb.resolve_backend(cb.AUTO, [RADEON], False), cb.CPU)
        self.assertEqual(cb.resolve_backend(cb.AUTO, [NVIDIA], False), cb.CUDA)
        self.assertEqual(cb.resolve_backend(cb.CPU, [NVIDIA], False), cb.CPU)

    def test_automatic_uses_directml_only_when_a_gpu_exists_and_none_is_nvidia(self):
        cases = (([RADEON], cb.DIRECTML), ([INTEL], cb.DIRECTML), ([INTEL, RADEON, SOFTWARE], cb.DIRECTML),
                 ([NVIDIA], cb.CUDA), ([INTEL, NVIDIA], cb.CUDA), ([RADEON, NVIDIA], cb.CUDA),
                 ([], cb.CPU), ([SOFTWARE], cb.CPU))
        for adapters, expected in cases:
            with self.subTest(adapters=[a.name for a in adapters]):
                self.assertEqual(cb.resolve_backend(cb.AUTO, adapters, True), expected)

    def test_manual_modes_are_honoured(self):
        self.assertEqual(cb.resolve_backend(cb.DIRECTML, [NVIDIA], True), cb.DIRECTML)
        self.assertEqual(cb.resolve_backend(cb.CUDA, [RADEON], True), cb.CUDA)
        self.assertEqual(cb.resolve_backend(cb.CPU, [RADEON], True), cb.CPU)


class StartupPlan(Folders):
    def plan(self, adapters, prefix="runtime", environ=None):
        return cb.plan_startup(self.root, self.data, environ={} if environ is None else environ,
                               prefix=str(self.root / prefix), adapters=adapters)

    def test_plain_installation_never_relaunches(self):
        plan = self.plan([RADEON])
        self.assertEqual((plan.backend, plan.runtime, plan.relaunch), (cb.CPU, cb.DEFAULT_RUNTIME, False))

    def test_amd_machine_switches_to_the_directml_runtime_once(self):
        self.install_dml_runtime()
        plan = self.plan([RADEON])
        self.assertEqual((plan.backend, plan.runtime, plan.relaunch), (cb.DIRECTML, cb.DML_RUNTIME, True))
        arrived = self.plan([RADEON], prefix=cb.DML_RUNTIME, environ={cb.ENV_HOP: "1", cb.ENV_RUNTIME: "dml"})
        self.assertEqual((arrived.backend, arrived.runtime, arrived.relaunch), (cb.DIRECTML, cb.DML_RUNTIME, False))

    def test_a_failed_switch_does_not_loop(self):
        self.install_dml_runtime()
        stuck = self.plan([RADEON], environ={cb.ENV_HOP: "1"})  # relaunched, still the default runtime
        self.assertEqual((stuck.backend, stuck.runtime, stuck.relaunch, stuck.fallback),
                         (cb.DIRECTML, cb.DEFAULT_RUNTIME, False, True))

    def test_an_unfinished_directml_start_stays_on_the_default_runtime_once(self):
        self.install_dml_runtime()
        launch = MagicMock()
        cb.relaunch(self.root, cb.DML_RUNTIME, hop=True, executable="app.exe", environ={}, popen=launch,
                    data_dir=self.data)
        self.assertTrue(cb.start_unfinished(self.data))  # written before the other runtime starts
        # The DirectML process itself is not held back by its own marker.
        arrived = self.plan([RADEON], prefix=cb.DML_RUNTIME, environ={cb.ENV_HOP: "1", cb.ENV_RUNTIME: "dml"})
        self.assertEqual((arrived.backend, arrived.relaunch, arrived.fallback), (cb.DIRECTML, False, False))
        # It never showed a window: the next ordinary start does not try again, and says so.
        plan = self.plan([RADEON])
        self.assertEqual((plan.backend, plan.runtime, plan.relaunch, plan.fallback),
                         (cb.DIRECTML, cb.DEFAULT_RUNTIME, False, True))
        self.assertFalse(cb.start_unfinished(self.data))
        again = self.plan([RADEON])  # the start after that tries DirectML once more
        self.assertEqual((again.backend, again.relaunch, again.fallback), (cb.DIRECTML, True, False))

    def test_a_finished_start_clears_the_marker_and_missing_is_fine(self):
        cb.mark_start(self.data)
        cb.clear_start(self.data)
        cb.clear_start(self.data)
        self.assertFalse(cb.start_unfinished(self.data))
        launch = MagicMock()
        cb.relaunch(self.root, cb.DEFAULT_RUNTIME, executable="app.exe", environ={}, popen=launch, data_dir=self.data)
        self.assertFalse(cb.start_unfinished(self.data))  # only a DirectML start is tracked

    def test_leaving_directml_goes_back_to_the_default_runtime(self):
        self.install_dml_runtime()
        self.save(cb.CUDA)
        plan = self.plan([RADEON], prefix=cb.DML_RUNTIME)
        self.assertEqual((plan.backend, plan.runtime, plan.relaunch), (cb.CUDA, cb.DEFAULT_RUNTIME, True))
        self.assertEqual(cb.wanted_runtime(self.root, self.data, [RADEON]), cb.DEFAULT_RUNTIME)

    def test_hardware_is_only_queried_for_automatic(self):
        with patch.object(cb, "enumerate_adapters", return_value=[RADEON]) as query:
            cb.plan_startup(self.root, self.data, environ={}, prefix="runtime")
            query.assert_called_once()
            query.reset_mock()
            self.install_dml_runtime()
            self.save(cb.CPU)
            cb.plan_startup(self.root, self.data, environ={}, prefix="runtime")
            query.assert_not_called()
            self.save(cb.AUTO)
            self.assertTrue(cb.plan_startup(self.root, self.data, environ={}, prefix="runtime").relaunch)
            query.assert_called_once()


class Environment(Folders):
    def test_decision_reaches_the_config_reader(self):
        self.install_dml_runtime()
        gpu = {"name": "AMD Radeon RX 7800 XT", "ordinal": 0}
        self.save(cb.DIRECTML, gpu, True)
        plan = cb.plan_startup(self.root, self.data, environ={}, prefix=cb.DML_RUNTIME, adapters=[])
        environ = {cb.ENV_HOP: "1", "PATH": "kept"}
        cb.apply_environment(plan, environ)
        self.assertEqual(environ[cb.ENV_RUNTIME], "dml")
        self.assertNotIn(cb.ENV_HOP, environ)
        self.assertEqual(environ["PATH"], "kept")
        self.assertEqual(cb.request_from_environment(environ), cb.Request(cb.DIRECTML, gpu, True))
        self.assertTrue(cb.feature_hidden("crepe", environ))
        self.assertFalse(cb.feature_hidden("fcpe", environ))

    def test_default_installation_publishes_the_old_behaviour(self):
        plan = cb.plan_startup(self.root, self.data, environ={}, prefix="runtime", adapters=[])
        environ = {cb.ENV_GPU: "stale", cb.ENV_FORCE_FP32: "1", cb.ENV_RUNTIME: "dml"}
        cb.apply_environment(plan, environ)
        self.assertEqual(environ, {cb.ENV_BACKEND: cb.CPU})
        self.assertFalse(any(cb.feature_hidden(name, environ) for name in cb.DIRECTML_HIDDEN_FEATURES))

    def test_nothing_published_means_no_request(self):
        self.assertEqual(cb.request_from_environment({}), cb.Request(None, None, False))
        self.assertEqual(cb.request_from_environment({cb.ENV_BACKEND: "vulkan", cb.ENV_GPU: "{broken"}),
                         cb.Request(None, None, False))


class Relaunch(unittest.TestCase):
    def test_launcher_gets_the_runtime_through_the_environment(self):
        launch = MagicMock()
        cb.relaunch("C:/app", cb.DML_RUNTIME, hop=True, executable="C:/app/Blackwhale RVCv2 Client.exe",
                    environ={cb.ENV_BACKEND: cb.CUDA, cb.ENV_GPU: "x", cb.ENV_FORCE_FP32: "1", "KEEP": "1"}, popen=launch)
        (command,), options = launch.call_args
        self.assertEqual(command, [str(Path("C:/app/Blackwhale RVCv2 Client.exe"))])
        self.assertEqual(options["env"], {cb.ENV_RUNTIME: "dml", cb.ENV_HOP: "1", "KEEP": "1"})
        self.assertEqual(options["cwd"], "C:/app")

    def test_back_to_the_default_runtime_clears_the_variable(self):
        env = cb.launch_environment(cb.DEFAULT_RUNTIME, {cb.ENV_RUNTIME: "dml", cb.ENV_HOP: "1"})
        self.assertEqual(env, {})

    def test_source_start_picks_the_interpreter_of_that_runtime(self):
        command = cb.launch_command("root", cb.DML_RUNTIME, executable="root/runtime/pythonw.exe")
        self.assertEqual(command, [str(Path("root") / cb.DML_RUNTIME / "pythonw.exe"),
                                   str(Path("root") / "rvc_ui_layout_prototype" / "app.py")])


class DevicePicking(unittest.TestCase):
    def test_saved_adapter_is_found_by_name_and_ordinal(self):
        names = ["NVIDIA GeForce RTX 3090", "Intel(R) UHD Graphics 770", "NVIDIA GeForce RTX 3090"]
        self.assertEqual(cb.match_device(names, {"name": "nvidia geforce  rtx 3090", "ordinal": 1}), 2)
        self.assertIsNone(cb.match_device(names, {"name": "NVIDIA GeForce RTX 3090", "ordinal": 5}))
        self.assertIsNone(cb.match_device(names, {"name": "AMD Radeon RX 7800 XT", "ordinal": 0}))
        self.assertIsNone(cb.match_device(names, None))

    def test_automatic_prefers_the_discrete_card(self):
        names = [INTEL.name, RADEON.name, SOFTWARE.name]
        self.assertEqual(cb.prefer_discrete(names, [INTEL, RADEON, SOFTWARE]), 1)
        self.assertEqual(cb.prefer_discrete([INTEL.name], [INTEL]), 0)
        self.assertIsNone(cb.prefer_discrete(["Unknown"], [INTEL, RADEON]))
        self.assertIsNone(cb.prefer_discrete(names, []))

    def test_settings_list_per_backend(self):
        twin = [NVIDIA, INTEL, NVIDIA, SOFTWARE]
        self.assertEqual(cb.selectable_adapters(twin, cb.CUDA), [
            (NVIDIA.name, {"name": NVIDIA.name, "ordinal": 0}),
            (NVIDIA.name + " (2)", {"name": NVIDIA.name, "ordinal": 1})])
        self.assertEqual([label for label, _ in cb.selectable_adapters([INTEL, RADEON, SOFTWARE], cb.DIRECTML)],
                         [INTEL.name, RADEON.name])
        self.assertEqual(cb.selectable_adapters(twin, cb.CPU), [])

    @unittest.skipIf(sys.platform == "win32", "queries the real hardware on Windows")
    def test_no_adapters_outside_windows(self):
        self.assertEqual(cb.enumerate_adapters(), [])


class ConfigAppliesTheRequest(unittest.TestCase):
    """configs.config with a stand-in torch: which device, precision and index it ends up with."""

    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(cb.take_failure)
        self.torch = types.SimpleNamespace(cuda=MagicMock(), backends=types.SimpleNamespace(
            mps=types.SimpleNamespace(is_available=lambda: False)))
        self.names = ["NVIDIA GeForce RTX 3090", "NVIDIA GeForce RTX 4070"]
        cuda = self.torch.cuda
        cuda.is_available.return_value = True
        cuda.device_count.side_effect = lambda: len(self.names)
        cuda.get_device_name.side_effect = lambda index: self.names[index]
        cuda.get_device_capability.return_value = (8, 9)
        cuda.get_device_properties.return_value = types.SimpleNamespace(total_memory=24 * GB)
        cuda.get_arch_list.return_value = ["sm_89"]
        injected = {}
        if "torch" not in sys.modules:
            try:
                import torch  # noqa: F401  the app runtime has it
            except ImportError:
                # No torch here: import the module against the stand-in, then forget both.
                injected = {"torch": self.torch}
                for name in ("configs.config", "tools.cuda_graph"):
                    self.addCleanup(sys.modules.pop, name, None)
        with patch.dict(sys.modules, injected):
            import configs.config as module
        self.module = module
        cells = [cell.cell_contents for cell in module.Config.__closure__]
        self.cls = next(item for item in cells if isinstance(item, type))
        for target, value in ((module, self.torch),):
            patcher = patch.object(target, "torch", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        smoke = patch.object(self.cls, "cuda_device_smoke_test", staticmethod(lambda device: (True, 16.0)))
        smoke.start()
        self.addCleanup(smoke.stop)

    def config(self, backend=None, gpu=None, force_fp32=False, dml=False):
        item = object.__new__(self.cls)
        item.device, item.is_half, item.n_cpu, item.gpu_name, item.gpu_mem = "cuda:0", True, 0, None, None
        item.json_config = {name: {"train": {"fp16_run": True}} for name in self.module.version_config_list}
        item.dml, item.instead, item.preprocess_per = dml, "", 3.7
        item.compute = cb.Request(backend, gpu, force_fp32)
        item.device_config()
        return item

    def test_no_request_keeps_the_first_cuda_device_in_half_precision(self):
        for backend in (None, cb.CUDA):
            item = self.config(backend)
            self.assertEqual((item.device, item.is_half), ("cuda:0", True))
        self.torch.cuda.set_device.assert_not_called()

    def test_chosen_gpu_becomes_the_current_cuda_device(self):
        item = self.config(cb.CUDA, {"name": "NVIDIA GeForce RTX 4070", "ordinal": 0})
        self.assertEqual((item.device, item.gpu_name), ("cuda:1", "NVIDIA GeForce RTX 4070"))
        self.torch.cuda.set_device.assert_called_once_with(1)

    def test_a_gpu_that_is_gone_requires_a_user_decision(self):
        with self.assertRaises(cb.ComputeUnavailableError):
            self.config(cb.CUDA, {"name": "AMD Radeon RX 7800 XT", "ordinal": 0})
        self.assertEqual(cb.actual_backend(), 'unavailable')

    def test_forced_fp32(self):
        item = self.config(cb.CUDA, force_fp32=True)
        self.assertEqual((item.device, item.is_half), ("cuda:0", False))
        self.assertFalse(any(value["train"]["fp16_run"] for value in item.json_config.values()))

    def test_cpu_request_ignores_an_available_gpu(self):
        item = self.config(cb.CPU)
        self.assertEqual((item.device, item.is_half), ("cpu", False))

    def test_directml_picks_the_discrete_adapter_unless_one_was_chosen(self):
        directml = types.SimpleNamespace(
            device_count=lambda: 2, device_name=lambda index: [INTEL.name, RADEON.name][index],
            default_device=lambda: 0, device=lambda index: "privateuseone:%d" % index)
        self.torch.cuda.is_available.return_value = False
        with patch.dict(sys.modules, {"torch_directml": directml}), \
                patch.object(cb, "enumerate_adapters", return_value=[INTEL, RADEON]):
            auto = self.config(cb.DIRECTML, dml=True)
            chosen = self.config(cb.DIRECTML, {"name": INTEL.name, "ordinal": 0}, dml=True)
        self.assertEqual((auto.device, auto.is_half, auto.gpu_name), ("privateuseone:1", False, RADEON.name))
        self.assertEqual(chosen.device, "privateuseone:0")


class SourceContracts(unittest.TestCase):
    def test_both_launchers_switch_runtime_and_fall_back(self):
        for name in ("packaging/Launcher.cs", "tools/DevLauncher.cs"):
            source = (ROOT / name).read_text(encoding="utf-8-sig")
            start = source.index('GetEnvironmentVariable("%s")' % cb.ENV_RUNTIME)
            block = source[start:source.index('string dll = Path.Combine(runtime, "python39.dll");', start)]
            self.assertIn('"%s"' % cb.DML_RUNTIME, block, name)
            self.assertIn('SetEnvironmentVariable("%s", null)' % cb.ENV_RUNTIME, block, name)

    def test_directml_rmvpe_does_not_need_dotenv(self):
        source = (ROOT / "infer" / "lib" / "rmvpe.py").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("rmvpe_root", "assets/rmvpe")', source)

    def test_engine_settings_follow_the_hidden_features(self):
        source = (ROOT / "rvc_ui_layout_prototype" / "realtime_backend.py").read_text(encoding="utf-8")
        for feature in ("vocoder",):
            self.assertIn('directml_hides("%s")' % feature, source)
            self.assertIn(feature, cb.DIRECTML_HIDDEN_FEATURES)
        self.assertIn('require_algorithm(f0method)', source)
        self.assertNotIn('output_noise', cb.DIRECTML_HIDDEN_FEATURES)


if __name__ == "__main__":
    unittest.main()
