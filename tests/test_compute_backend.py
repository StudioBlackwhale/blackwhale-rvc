"""Processing backend choice, identity, restart and migration without opening a GPU."""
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

    def install_windows_ml(self):
        capi = self.root / "runtime/Lib/site-packages/onnxruntime/capi"
        info = capi.parents[1] / "onnxruntime-1.32.0.dist-info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "METADATA").write_text("Name: onnxruntime\nVersion: 1.32.0\n", encoding="utf-8")
        files = (capi / "onnxruntime.dll", capi / "onnxruntime_providers_shared.dll",
                 capi / "onnxruntime_pybind11_state.pyd", self.root / "assets/rmvpe/rmvpe.onnx")
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        return files

    def legacy_choice(self, gpu):
        path = self.data / cb.PREFERENCE_FILE
        path.write_text(json.dumps({"version": 1, "mode": "directml", "gpu": gpu, "force_fp32": True}),
                        encoding="utf-8")
        return path

    def save(self, mode=cb.AUTO, gpu=None, force_fp32=False):
        cb.save_preference(self.data, cb.Preference(mode, gpu, force_fp32))


class SavedChoice(Folders):
    def test_missing_or_broken_file_is_the_default(self):
        self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)
        (self.data / cb.PREFERENCE_FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)

    def test_dpdfnet_cuda_requires_an_explicit_preference_and_a_matching_device(self):
        for raw in ({}, {"dpdfnet_cuda": 1}, {"dpdfnet_cuda": "yes"}):
            self.assertFalse(cb.preference(raw).dpdfnet_cuda)
        pref = cb.Preference(cb.AUTO, None, False, True)
        cb.save_preference(self.data, pref)
        self.assertEqual(cb.load_preference(self.data), pref)
        for mode, blocked, active in [(cb.CUDA, False, True), (cb.CUDA, True, False),
                                      (cb.CPU, False, False), (cb.WINDOWS_ML, False, False)]:
            env = {cb.ENV_DPDFNET_CUDA: "1"}
            cb.apply_environment(cb.StartupPlan(pref, mode, blocked), env)
            self.assertEqual(cb.ENV_DPDFNET_CUDA in env, active)
            self.assertNotIn(cb.ENV_DPDFNET_CUDA, cb.launch_environment(env))
            with patch.dict(os.environ, env, clear=True):
                for dev in ("cuda:2", "cuda", "cpu", "cuda:bad", "xpu:0"):
                    expected = "cuda:2" if active and dev == "cuda:2" else None
                    self.assertEqual(cb.dpdfnet_cuda_device(types.SimpleNamespace(device=dev)), expected)

    def test_round_trip_and_field_validation(self):
        gpu = {"name": "AMD Radeon RX 7800 XT", "ordinal": 1}
        self.save(cb.WINDOWS_ML, gpu, True)
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.WINDOWS_ML, gpu, True))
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
        for mode in (cb.CUDA, cb.WINDOWS_ML):
            for adapters in ([], [RADEON], [NVIDIA], [INTEL, RADEON]):
                self.assertEqual(cb.resolve_backend(mode, adapters, False), mode)
        self.assertEqual(cb.resolve_backend(cb.AUTO, [RADEON], False), cb.CPU)
        self.assertEqual(cb.resolve_backend(cb.AUTO, [NVIDIA], False), cb.CUDA)
        self.assertEqual(cb.resolve_backend(cb.CPU, [NVIDIA], False), cb.CPU)

    def test_only_vendor_cards_in_windows_ml(self):
        devices = [NVIDIA, SOFTWARE, RADEON, A("Unknown", 0, 1, False), INTEL]
        self.assertEqual([g["name"] for _, g in cb.selectable_adapters(devices, cb.WINDOWS_ML)],
                         [RADEON.name, INTEL.name])
        self.assertEqual([g["name"] for _, g in cb.selectable_adapters(devices, cb.AUTO)],
                         [NVIDIA.name, RADEON.name, INTEL.name])
        self.assertIsNone(cb.winml_vendor({"name": NVIDIA.name, "ordinal": 0}, devices))
        self.assertEqual(cb.winml_vendor(cb._default_gpu(devices), devices), cb.VENDOR_AMD)

    def test_automatic_prefers_cuda_then_windows_ml_then_cpu(self):
        cases = (([RADEON], cb.WINDOWS_ML), ([INTEL], cb.WINDOWS_ML), ([INTEL, RADEON, SOFTWARE], cb.WINDOWS_ML),
                 ([NVIDIA], cb.CUDA), ([INTEL, NVIDIA], cb.CUDA), ([RADEON, NVIDIA], cb.CUDA),
                 ([], cb.CPU), ([SOFTWARE], cb.CPU))
        for adapters, expected in cases:
            with self.subTest(adapters=[a.name for a in adapters]):
                self.assertEqual(cb.resolve_backend(cb.AUTO, adapters, True), expected)

    def test_manual_modes_are_honoured(self):
        self.assertEqual(cb.resolve_backend(cb.WINDOWS_ML, [NVIDIA], True), cb.WINDOWS_ML)
        self.assertEqual(cb.resolve_backend(cb.CUDA, [RADEON], True), cb.CUDA)
        self.assertEqual(cb.resolve_backend(cb.CPU, [RADEON], True), cb.CPU)


class StartupPlan(Folders):
    def plan(self, adapters):
        return cb.plan_startup(self.root, self.data, adapters=adapters)

    def test_bundled_cpu_torch_does_not_select_an_attached_nvidia_gpu(self):
        lib = self.root / "runtime/Lib/site-packages/torch/lib"
        lib.mkdir(parents=True)
        (lib / "torch_cpu.dll").touch()
        self.assertFalse(cb.cuda_runtime_available(self.root))
        self.assertEqual(self.plan([NVIDIA]), cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.CPU))
        self.install_windows_ml()
        plan = self.plan([NVIDIA, RADEON, INTEL])
        self.assertFalse(plan.fallback)
        self.assertEqual((plan.backend, plan.winml_device), (cb.WINDOWS_ML, 1))
        self.assertEqual(plan.preference.gpu, {"name": RADEON.name, "ordinal": 0})
        plan = self.plan([NVIDIA, SOFTWARE, INTEL])
        self.assertEqual((plan.backend, plan.winml_device), (cb.WINDOWS_ML, 2))
        (lib / "torch_cuda.dll").touch()
        self.assertFalse(cb.cuda_runtime_available(self.root))
        (lib / "c10_cuda.dll").touch()
        self.assertEqual(self.plan([NVIDIA, RADEON]).backend, cb.CUDA)

    def test_missing_cuda_libraries_keep_explicit_preferences_for_recovery(self):
        lib = self.root / "runtime/Lib/site-packages/torch/lib"
        lib.mkdir(parents=True)
        (lib / "torch_cpu.dll").touch()
        self.install_windows_ml()
        gpu = {"name": NVIDIA.name, "ordinal": 0}
        for mode, device in ((cb.CUDA, None), (cb.CUDA, gpu), (cb.AUTO, gpu)):
            with self.subTest(mode=mode, device=device):
                saved = cb.Preference(mode, device, True, True)
                cb.save_preference(self.data, saved)
                plan = self.plan([NVIDIA, RADEON])
                self.assertTrue(plan.fallback)
                self.assertEqual(plan.preference, saved)
                env = {cb.ENV_DPDFNET_CUDA: "1"}
                cb.apply_environment(plan, env)
                self.assertIn(cb.ENV_BLOCKED, env)
                self.assertNotIn(cb.ENV_DPDFNET_CUDA, env)
                self.assertEqual(cb.load_preference(self.data), saved)
        self.legacy_choice(None)
        plan = self.plan([NVIDIA, INTEL])
        self.assertEqual((plan.backend, plan.winml_device), (cb.WINDOWS_ML, 1))

    def test_unified_installation_has_one_backend_for_amd_and_intel(self):
        self.assertNotIn("directml", cb.MODES)
        self.assertNotIn("directml", cb.BACKENDS)
        self.assertFalse(cb.winml_available(self.root))
        self.assertEqual(self.plan([RADEON]).backend, cb.CPU)
        required = self.install_windows_ml()
        self.assertTrue(cb.winml_available(self.root))
        for path in required:
            with self.subTest(path=path):
                path.unlink()
                self.assertFalse(cb.winml_available(self.root))
                path.touch()
        self.assertFalse((self.root / "rvc-build.json").exists())
        self.assertEqual(self.plan([INTEL]).backend, cb.WINDOWS_ML)
        self.assertEqual(self.plan([RADEON]).backend, cb.WINDOWS_ML)

    def test_incomplete_or_mixed_ort_distributions_are_unavailable(self):
        self.install_windows_ml()
        site = self.root / "runtime/Lib/site-packages"
        self.assertEqual(cb.ort_distribution_version(site), "1.32.0")
        for name in ("onnxruntime", "onnxruntime_windowsml", "onnxruntime_directml",
                     "onnxruntime_gpu", "onnxruntime_openvino"):
            with self.subTest(name=name), tempfile.TemporaryDirectory(
                    dir=site, prefix=name + "-1.", suffix=".dist-info") as tmp:
                package = name.replace("_", "-")
                (Path(tmp) / "METADATA").write_text(f"Name: {package}\nVersion: 1\n", encoding="utf-8")
                self.assertFalse(cb.winml_available(self.root))
                with self.assertRaises(cb.ComputeUnavailableError):
                    cb.ort_distribution_version(site)
        (site / "onnxruntime-1.32.0.dist-info/METADATA").unlink()
        self.assertFalse(cb.winml_available(self.root))

    def test_stale_compat_files_cannot_select_a_second_runtime(self):
        legacy = self.root / "runtime-dml"
        legacy.mkdir()
        for dll in ("python39.dll", "python312.dll"):
            (legacy / dll).touch()
        with patch.dict(os.environ, {"BLACKWHALE_RUNTIME_LAYOUT": "compat", "BLACKWHALE_RUNTIME": "dml"}):
            self.assertFalse(cb.winml_available(self.root))
            self.assertEqual(self.plan([RADEON]).backend, cb.CPU)
            self.install_windows_ml()
            plan = self.plan([RADEON])
            self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, 0, False))

    def test_legacy_adapter_migrates_by_name_and_ordinal_without_writing_settings(self):
        self.install_windows_ml()
        gpu = {"name": RADEON.name, "ordinal": 1}
        path = self.legacy_choice(gpu)
        original = path.read_bytes()
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.WINDOWS_ML, gpu, True))
        plan = self.plan([RADEON, SOFTWARE, INTEL, RADEON])
        self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, 3, False))
        env = {}
        cb.apply_environment(plan, env)
        self.assertEqual(cb.request_from_environment(env), cb.Request(cb.WINDOWS_ML, gpu, True))
        self.assertEqual(path.read_bytes(), original)
        cb.save_preference(self.data, plan.preference)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["mode"], cb.WINDOWS_ML)

    def test_legacy_automatic_card_resolves_to_discrete_without_overwriting_the_user_choice(self):
        self.install_windows_ml()
        path = self.legacy_choice(None)
        original = path.read_bytes()
        plan = self.plan([SOFTWARE, INTEL, RADEON])
        self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, 2, False))
        env = {}
        cb.apply_environment(plan, env)
        self.assertEqual(cb.request_from_environment(env),
                         cb.Request(cb.WINDOWS_ML, {"name": RADEON.name, "ordinal": 0}, True))
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(self.plan([SOFTWARE]).fallback)
        self.save(cb.WINDOWS_ML, None)
        self.assertTrue(self.plan([INTEL, RADEON]).fallback)

    def test_nvidia_experimental_and_legacy_pins_keep_the_card_on_cuda(self):
        gpu = {"name": NVIDIA.name, "ordinal": 0}
        for mode in ("directml", "winml"):
            with self.subTest(mode=mode):
                self.save(mode, gpu, True)
                plan = self.plan([RADEON, SOFTWARE, NVIDIA])
                self.assertEqual(plan, cb.StartupPlan(cb.Preference(cb.CUDA, gpu, True), cb.CUDA))
                self.assertEqual(cb.load_preference(self.data).mode, cb.WINDOWS_ML)
                self.assertTrue(self.plan([RADEON]).fallback)
        self.legacy_choice(None)
        self.assertEqual(self.plan([NVIDIA]).backend, cb.CUDA)
        self.assertEqual(self.plan([INTEL, NVIDIA]).backend, cb.CUDA)
        self.assertEqual(cb.load_effective_preference(self.data, [INTEL, NVIDIA]).mode, cb.CUDA)

    def test_legacy_missing_or_corrupt_selection_never_substitutes_a_sibling_adapter(self):
        self.install_windows_ml()
        for ordinal in (1, -1, False, "0"):
            with self.subTest(ordinal=ordinal):
                path = self.legacy_choice({"name": RADEON.name, "ordinal": ordinal})
                original = path.read_bytes()
                plan = self.plan([RADEON, INTEL])
                self.assertTrue(plan.fallback)
                self.assertIsNone(plan.winml_device)
                self.assertEqual(path.read_bytes(), original)

    def test_automatic_with_specific_missing_gpu_requires_consent_for_cpu(self):
        self.save(cb.AUTO, {"name": RADEON.name, "ordinal": 1}, True)
        for present in (False, True):
            if present:
                self.install_windows_ml()
            with self.subTest(winml_files=present):
                plan = self.plan([INTEL])
                self.assertTrue(plan.fallback)
                self.assertEqual(plan.preference, cb.load_preference(self.data))
                env = {}
                cb.apply_environment(plan, env)
                self.assertIn(cb.ENV_BLOCKED, env)
                self.assertEqual(cb.request_from_environment(env).gpu, plan.preference.gpu)

    def test_missing_windows_ml_files_block_saved_gpu_without_changing_choice(self):
        path = self.legacy_choice({"name": RADEON.name, "ordinal": 0})
        previous = path.read_bytes()
        plan = self.plan([RADEON])
        self.assertEqual((plan.backend, plan.fallback, plan.winml_device), (cb.WINDOWS_ML, True, None))
        env = {cb.ENV_WINML_DEVICE: "1"}
        cb.apply_environment(plan, env)
        self.assertIn(cb.ENV_BLOCKED, env)
        self.assertNotIn(cb.ENV_WINML_DEVICE, env)
        self.assertEqual(path.read_bytes(), previous)

    def test_automatic_prefers_the_discrete_card_and_retains_the_true_dxgi_position(self):
        self.install_windows_ml()
        twin = RADEON._replace(dedicated_memory=GB)
        for cards, slot, adapter, ordinal in (
                ([SOFTWARE, INTEL, RADEON], 2, RADEON, 0),
                ([INTEL], 0, INTEL, 0),
                ([RADEON, SOFTWARE, RADEON], 0, RADEON, 0),
                ([twin, SOFTWARE, RADEON], 2, RADEON, 1)):
            with self.subTest(cards=cards):
                plan = self.plan(cards)
                self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, slot, False))
                env = {}
                cb.apply_environment(plan, env)
                self.assertEqual(cb.request_from_environment(env).gpu, {"name": adapter.name, "ordinal": ordinal})
                self.assertEqual(env[cb.ENV_WINML_DEVICE], str(slot))
        self.assertFalse((self.data / cb.PREFERENCE_FILE).exists())

    def test_auto_respects_a_saved_integrated_card(self):
        self.install_windows_ml()
        gpu = {"name": INTEL.name, "ordinal": 0}
        self.save(cb.AUTO, gpu)
        plan = self.plan([RADEON, SOFTWARE, INTEL])
        self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, 2, False))
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.AUTO, gpu, False))

    def test_auto_respects_saved_gpu_on_mixed_machine(self):
        self.install_windows_ml()
        for card, backend, slot in ((NVIDIA, cb.CUDA, None), (RADEON, cb.WINDOWS_ML, 2)):
            with self.subTest(saved=card.name):
                self.save(cb.AUTO, {"name": card.name, "ordinal": 0})
                plan = self.plan([NVIDIA, SOFTWARE, RADEON])
                self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (backend, slot, False))

    def test_auto_skips_unrecognized_hardware_and_explicit_missing_provider_blocks(self):
        self.save(cb.AUTO, {"name": RADEON.name, "ordinal": 0})
        plan = self.plan([NVIDIA, RADEON])
        self.assertEqual((plan.backend, plan.fallback), (cb.WINDOWS_ML, True))
        self.save(cb.AUTO)
        self.install_windows_ml()
        other = A("Unknown GPU", 1, 32 * GB, False)
        self.assertEqual(self.plan([other]).backend, cb.CPU)
        self.assertEqual(self.plan([other, INTEL]).winml_device, 1)

    def test_hardware_query_is_limited_to_automatic_and_windows_ml(self):
        self.install_windows_ml()
        with patch.object(cb, "enumerate_adapters", return_value=[RADEON]) as query:
            cb.plan_startup(self.root, self.data)
            query.assert_called_once()
            query.reset_mock()
            for mode in (cb.CPU, cb.CUDA):
                self.save(mode)
                cb.plan_startup(self.root, self.data)
            query.assert_not_called()
            self.save(cb.WINDOWS_ML, {"name": RADEON.name, "ordinal": 0})
            self.assertEqual(cb.plan_startup(self.root, self.data).winml_device, 0)
            query.assert_called_once()


class Environment(Folders):
    def test_decision_reaches_the_config_reader(self):
        self.install_windows_ml()
        gpu = {"name": RADEON.name, "ordinal": 0}
        self.save(cb.WINDOWS_ML, gpu, True)
        plan = cb.plan_startup(self.root, self.data, adapters=[INTEL, RADEON])
        environ = {"BLACKWHALE_RUNTIME_HOP": "1", "BLACKWHALE_DML_ORT_DEVICE": "2", "PATH": "kept"}
        cb.apply_environment(plan, environ)
        self.assertEqual(environ[cb.ENV_WINML_DEVICE], "1")
        self.assertNotIn("BLACKWHALE_RUNTIME_HOP", environ)
        self.assertNotIn("BLACKWHALE_DML_ORT_DEVICE", environ)
        self.assertEqual(environ["PATH"], "kept")
        self.assertEqual(cb.request_from_environment(environ), cb.Request(cb.WINDOWS_ML, gpu, True))

    def test_cpu_selection_forgets_stale_gpu_runtime_and_inference_state(self):
        plan = cb.plan_startup(self.root, self.data, adapters=[])
        environ = {cb.ENV_GPU: "stale", cb.ENV_FORCE_FP32: "1", "BLACKWHALE_RUNTIME": "dml",
                   cb.ENV_WINML_DEVICE: "1", cb.ENV_ACTUAL: cb.WINDOWS_ML, cb.ENV_BLOCKED: "stale"}
        cb.apply_environment(plan, environ)
        self.assertEqual(environ, {cb.ENV_BACKEND: cb.CPU})

    def test_nothing_published_means_no_request(self):
        self.assertEqual(cb.request_from_environment({}), cb.Request(None, None, False))
        self.assertEqual(cb.request_from_environment({cb.ENV_BACKEND: "vulkan", cb.ENV_GPU: "{broken"}),
                         cb.Request(None, None, False))


class Relaunch(unittest.TestCase):
    def test_restart_keeps_the_launcher_and_clears_previous_device_selection(self):
        launch = MagicMock()
        cb.relaunch("C:/app", executable="C:/app/Blackwhale RVCv2 Client.exe",
                    environ={cb.ENV_BACKEND: cb.CUDA, cb.ENV_GPU: "x", cb.ENV_FORCE_FP32: "1",
                             cb.ENV_WINML_DEVICE: "2", "KEEP": "1"}, popen=launch)
        launch.assert_called_once()
        (command,), options = launch.call_args
        self.assertEqual(command, [str(Path("C:/app/Blackwhale RVCv2 Client.exe"))])
        self.assertEqual(options["env"], {"KEEP": "1"})
        self.assertEqual(options["cwd"], "C:/app")
        self.assertTrue(options["close_fds"])

    def test_restart_clears_legacy_runtime_and_adapter_overrides(self):
        inherited = {"BLACKWHALE_RUNTIME_LAYOUT": "compat", "BLACKWHALE_RUNTIME": "dml",
                     "BLACKWHALE_RUNTIME_HOP": "1", "BLACKWHALE_DML_ORT_DEVICE": "3"}
        self.assertEqual(cb.launch_environment(inherited), {})
        self.assertEqual(len(inherited), 4)

    def test_source_start_uses_the_single_interpreter(self):
        for exe in ("python.exe", "pythonw.exe"):
            with self.subTest(executable=exe):
                command = cb.launch_command("root", executable="root/runtime/" + exe)
                self.assertEqual(command, [str(Path("root") / "runtime" / exe), "-B",
                                           str(Path("root") / "rvc_ui_layout_prototype" / "app.py")])


class IndirectDisplays(unittest.TestCase):
    def test_display_alias_is_not_a_gpu_and_does_not_renumber_hardware(self):
        first, mirror, second = [NVIDIA._replace(luid=i) for i in (10, 11, 12)]
        raw = [first, mirror, SOFTWARE, second, RADEON]
        with patch.object(sys, "platform", "win32"), patch.object(cb, "_dxgi_adapters", return_value=raw), \
                patch.object(cb, "_indirect_display_only", side_effect=lambda luid: luid == 11):
            devices = cb.enumerate_adapters()
        self.assertEqual(cb.hardware_adapters(devices), [first, second, RADEON])
        for mode in (cb.AUTO, cb.CUDA):
            choices = cb.selectable_adapters(devices, mode)
            self.assertEqual([g["ordinal"] for _, g in choices if g["name"] == NVIDIA.name], [0, 1])
        self.assertEqual(cb._winml_index({"name": RADEON.name, "ordinal": 0}, devices), 4)
        self.assertIsNone(cb.auto_gpu_backend({"name": NVIDIA.name, "ordinal": 2}, devices))
        self.assertEqual(cb.resolve_backend(cb.AUTO, [devices[1]]), cb.CPU)

    def test_only_confirmed_nonrendering_indirect_displays_are_filtered(self):
        import ctypes as ct

        def open_adapter(ptr):
            self.assertEqual((ptr._obj.low, ptr._obj.high), (42, 0xFFFFFFFF))
            ptr._obj.handle = 19
            return 0

        def query(ptr):
            info = ptr._obj
            self.assertEqual((info.handle, info.type, info.size), (19, 15, 4))
            ct.c_uint32.from_address(info.data).value = flags
            return status

        with patch.object(ct, "windll", create=True) as dll:
            api = dll.gdi32
            api.__getitem__.side_effect = lambda name: getattr(api, name)
            api.D3DKMTOpenAdapterFromLuid.side_effect = open_adapter
            api.D3DKMTQueryAdapterInfo.side_effect = query
            for flags, status, expected in ((0x342, 0, True), (0x231B, 0, False),
                                            (0x41, 0, False), (0x342, -1, False)):
                self.assertEqual(cb._indirect_display_only(0xFFFFFFFF0000002A), expected)
                api.D3DKMTCloseAdapter.assert_called_once()
                for call in (api.D3DKMTOpenAdapterFromLuid, api.D3DKMTQueryAdapterInfo, api.D3DKMTCloseAdapter):
                    self.assertEqual(call.argtypes, [ct.POINTER(type(call.call_args.args[0]._obj))])
                    self.assertIs(call.restype, ct.c_int32)
                self.assertEqual(api.D3DKMTCloseAdapter.call_args.args[0]._obj.value, 19)
                api.D3DKMTCloseAdapter.reset_mock()
            api.D3DKMTOpenAdapterFromLuid.side_effect = OSError
            self.assertFalse(cb._indirect_display_only(42))
            api.D3DKMTCloseAdapter.assert_not_called()


class DevicePicking(unittest.TestCase):
    def test_saved_adapter_is_found_by_name_and_ordinal(self):
        names = ["NVIDIA GeForce RTX 3090", "Intel(R) UHD Graphics 770", "NVIDIA GeForce RTX 3090"]
        self.assertEqual(cb.match_device(names, {"name": "nvidia geforce  rtx 3090", "ordinal": 1}), 2)
        self.assertIsNone(cb.match_device(names, {"name": "NVIDIA GeForce RTX 3090", "ordinal": 5}))
        self.assertIsNone(cb.match_device(names, {"name": "AMD Radeon RX 7800 XT", "ordinal": 0}))
        self.assertIsNone(cb.match_device(names, None))

    def test_settings_list_per_backend(self):
        twin = [NVIDIA, INTEL, NVIDIA, SOFTWARE]
        self.assertEqual(cb.selectable_adapters(twin, cb.CUDA), [
            (NVIDIA.name, {"name": NVIDIA.name, "ordinal": 0}),
            (NVIDIA.name + " (2)", {"name": NVIDIA.name, "ordinal": 1})])
        self.assertEqual([label for label, _ in cb.selectable_adapters([INTEL, RADEON, SOFTWARE], cb.WINDOWS_ML)],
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
        cuda.current_device.return_value = 0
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
        self.smoke = self.cls.cuda_device_smoke_test
        smoke = patch.object(self.cls, "cuda_device_smoke_test", staticmethod(lambda device: (True, 16.0)))
        smoke.start()
        self.addCleanup(smoke.stop)

    def config(self, backend=None, gpu=None, force_fp32=False):
        item = object.__new__(self.cls)
        item.device, item.is_half, item.n_cpu, item.gpu_name, item.gpu_mem = "cuda:0", True, 0, None, None
        item.json_config = {name: {"train": {"fp16_run": True}} for name in self.module.version_config_list}
        item.instead, item.preprocess_per = "", 3.7
        item.compute = cb.Request(backend, gpu, force_fp32)
        item.device_config()
        return item

    def test_no_request_keeps_the_first_cuda_device_in_half_precision(self):
        for backend in (None, cb.CUDA):
            item = self.config(backend)
            self.assertEqual((item.device, item.is_half), ("cuda:0", True))
        self.torch.cuda.set_device.assert_not_called()

    def test_xpu_alongside_cuda_does_not_change_the_cuda_probe_target(self):
        self.torch.xpu = types.SimpleNamespace(is_available=lambda: True)
        item = self.config()
        self.assertEqual((item.device, item.gpu_name), ("cuda:0", self.names[0]))

    def test_cuda_auto_skips_incompatible_first_gpu_but_keeps_explicit_requests(self):
        self.names[0] = "NVIDIA GeForce GTX 1080"
        self.torch.cuda.get_arch_list.return_value = ["sm_75", "sm_86"]
        self.torch.cuda.get_device_capability.side_effect = lambda index: [(6, 1), (8, 9)][index]
        self.assertEqual(self.config(cb.CUDA).device, "cuda:1")
        self.torch.cuda.set_device.assert_called_once_with(1)
        with self.assertRaises(cb.ComputeUnavailableError):
            self.config(cb.CUDA, {"name": self.names[0], "ordinal": 0})
        self.assertIn("sm_61", cb.take_failure())

    def test_chosen_gpu_becomes_the_current_cuda_device(self):
        item = self.config(cb.CUDA, {"name": "NVIDIA GeForce RTX 4070", "ordinal": 0})
        self.assertEqual((item.device, item.gpu_name), ("cuda:1", "NVIDIA GeForce RTX 4070"))
        self.torch.cuda.set_device.assert_called_once_with(1)

    def test_a_gpu_that_is_gone_requires_a_user_decision(self):
        with self.assertRaises(cb.ComputeUnavailableError):
            self.config(cb.CUDA, {"name": "AMD Radeon RX 7800 XT", "ordinal": 0})
        self.assertEqual(cb.actual_backend(), 'unavailable')

    def test_fp32_model_and_memory_rules_are_independent(self):
        for name, capability, memory, expected in (
            ("NVIDIA GeForce GTX 1660 Ti", (7, 5), 6, True),
            ("NVIDIA GTX 1660Ti", (7, 5), 6, True),
            ("NVIDIA GeForce GTX1650 SUPER", (7, 5), 8, True),
            ("NVIDIA GeForce GTX 1080 Ti", (6, 1), 11, True),
            ("Tesla P40", (6, 1), 24, True),
            ("NVIDIA GeForce RTX 4060 Ti 16GB", (8, 9), 16, False),
            ("NVIDIA RTX 5080 16GB", (12, 0), 16, False),
            ("Tesla V100 16GB", (7, 0), 16, False),
            ("NVIDIA RTX A2000", (8, 6), 4, True),
        ):
            with self.subTest(gpu=name):
                self.assertEqual(self.cls.should_force_fp32(name, capability, memory), expected)

    def test_verified_cuda_uses_compatible_binary_or_ptx_and_selected_current_device(self):
        self.torch.cuda.current_device.return_value = 1
        self.torch.cuda.get_arch_list.return_value = ["sm_75", "sm_86"]
        self.assertEqual(self.config(cb.CUDA).device, "cuda:0")
        self.torch.cuda.set_device.assert_called_once_with(0)
        self.assertEqual(cb.actual_backend(), cb.CUDA)
        self.assertTrue(self.cls.cuda_arch_supported((12, 0), ["compute_90"]))
        self.assertTrue(self.cls.cuda_arch_supported((8, 9), []))
        self.assertFalse(self.cls.cuda_arch_supported((8, 6), ["sm_89", "sm_90"]))

    def test_unavailable_driver_or_incompatible_binary_never_publishes_cuda(self):
        for driver, arches in ((False, ["sm_89"]), (True, ["sm_75", "sm_90"])):
            with self.subTest(driver=driver):
                self.torch.cuda.is_available.return_value = driver
                self.torch.cuda.get_arch_list.return_value = arches
                with self.assertRaises(cb.ComputeUnavailableError):
                    self.config(cb.CUDA)
                self.assertEqual(cb.actual_backend(), "unavailable")
                self.assertTrue(cb.take_failure())

    def test_wrong_kernel_result_is_a_failure(self):
        self.torch.float32 = "float32"
        self.torch.ones = MagicMock()
        probe = self.torch.ones.return_value
        probe.__mul__.return_value.sum.return_value.item.return_value = float("nan")
        ok, reason = self.smoke("cuda:0")
        self.assertFalse(ok)
        self.assertIn("kernel", reason)
        self.torch.cuda.synchronize.assert_called_once_with("cuda:0")

    def test_failed_kernel_blocks_conversion_instead_of_switching_to_cpu(self):
        with patch.object(self.cls, "cuda_device_smoke_test", return_value=(False, "kernel failed")):
            with self.assertRaises(cb.ComputeUnavailableError):
                self.config(cb.CUDA)
        self.assertEqual(cb.actual_backend(), "unavailable")
        self.assertEqual(cb.take_failure(), "kernel failed")

    def test_windows_ml_preprocessing_requires_the_selected_dxgi_slot(self):
        gpu = {"name": RADEON.name, "ordinal": 0}
        os.environ.pop(cb.ENV_BLOCKED, None)
        os.environ.pop(cb.ENV_WINML_DEVICE, None)
        os.environ.update({cb.ENV_BACKEND: cb.WINDOWS_ML, cb.ENV_GPU: json.dumps(gpu)})
        with patch.object(cb, "enumerate_adapters", return_value=[INTEL, RADEON]):
            with self.assertRaises(cb.ComputeUnavailableError):
                self.config(cb.WINDOWS_ML, gpu)
        self.assertEqual(cb.actual_backend(), "unavailable")
        self.torch.cuda.is_available.assert_not_called()

    def test_forced_fp32(self):
        item = self.config(cb.CUDA, force_fp32=True)
        self.assertEqual((item.device, item.is_half), ("cuda:0", False))
        self.assertFalse(any(value["train"]["fp16_run"] for value in item.json_config.values()))

    def test_cpu_request_ignores_an_available_gpu(self):
        item = self.config(cb.CPU)
        self.assertEqual((item.device, item.is_half), ("cpu", False))

    def test_windows_ml_config_uses_verified_gpu_with_fp32_cpu_host(self):
        for slot, card in ((0, INTEL), (1, RADEON)):
            with self.subTest(card=card.name), patch.object(cb, "enumerate_adapters",
                                                            return_value=[INTEL, RADEON]):
                gpu = {"name": card.name, "ordinal": 0}
                cb.apply_environment(cb.StartupPlan(cb.Preference(cb.WINDOWS_ML, gpu, False),
                                                    cb.WINDOWS_ML, winml_device=slot))
                item = self.config(cb.WINDOWS_ML, gpu)
                self.assertEqual((item.device, item.is_half, item.gpu_name), ("cpu", False, card.name))
                self.assertFalse(item.use_jit)
                self.assertFalse(any(value["train"]["fp16_run"] for value in item.json_config.values()))
                self.assertEqual(cb.actual_backend(), cb.WINDOWS_ML)
        self.torch.cuda.is_available.assert_not_called()


class SourceContracts(unittest.TestCase):
    def test_both_launchers_always_load_the_unified_python(self):
        for name in ("packaging/Launcher.cs", "tools/DevLauncher.cs"):
            source = (ROOT / name).read_text(encoding="utf-8-sig")
            self.assertIn('Path.Combine(runtime, "python314.dll")', source, name)
            for obsolete in ("python39.dll", "python312.dll", "runtime-dml", "BLACKWHALE_COMPAT"):
                self.assertNotIn(obsolete, source, name)
            self.assertIn('SetEnvironmentVariable("BLACKWHALE_RUNTIME", null)', source, name)

    def test_pitch_model_is_selected_by_the_windows_ml_layer(self):
        source = (ROOT / "infer/lib/rmvpe.py").read_text(encoding="utf-8")
        self.assertNotIn("privateuseone", source)
        self.assertNotIn("torch_directml", source)
        self.assertNotIn("onnxruntime.InferenceSession", source)

    def test_engine_checks_algorithm_before_inference(self):
        source = (ROOT / "rvc_ui_layout_prototype" / "realtime_backend.py").read_text(encoding="utf-8")
        self.assertIn('require_algorithm(f0method)', source)
        self.assertNotIn('directml_hides', source)


if __name__ == "__main__":
    unittest.main()
