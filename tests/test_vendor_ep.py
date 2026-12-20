"""Provider selection and failure safety without requiring three different GPUs."""
from contextlib import contextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from unittest import TestCase

from configs import compute_backend as cb
from infer.modules.onnx import vendor_ep as v, winml_session as ws, winml_backend as wb


def _device(vendor, slot, name, kind="GPU", ov_device="GPU.0"):
    info = dict(Description=name, LUID=str(10 + slot), DxgiAdapterNumber=str(slot))
    hardware = SimpleNamespace(type=kind, vendor_id=vendor, device_id=111, metadata=info)
    return SimpleNamespace(ep_name=v.PROVIDERS[vendor], device=hardware,
                           ep_metadata=dict(ov_device=ov_device, version="1.9"))


class Vendor(TestCase):
    def setUp(self):
        self.cards = [cb.Adapter("RTX", cb.VENDOR_NVIDIA, 10, False),
                      cb.Adapter("Arc", cb.VENDOR_INTEL, 3, False),
                      cb.Adapter("RX", cb.VENDOR_AMD, 9, False)]
        self.intel = _device(cb.VENDOR_INTEL, 1, "Arc")
        self.amd = _device(cb.VENDOR_AMD, 2, "RX")
        self.amd.ep_metadata.update(hip_ordinal="0", arch="gfx1100")
        self.ort = Mock()
        self.ort.OrtHardwareDeviceType.GPU = "GPU"
        self.ort.get_ep_devices.return_value = [self.amd, self.intel]
        self.opts = self.ort.SessionOptions.return_value
        self.opts.get_session_config_entry.side_effect = lambda k: {
            "device_id": "0", "profile": "migraphx", "hiprtc_disable_processes": "1"
        }[k.rsplit(".", 1)[-1]]
        self.native = self.ort.InferenceSession.return_value
        self.native.get_inputs.return_value = self.native.get_outputs.return_value = []
        for p in [patch.object(cb, "enumerate_adapters", return_value=self.cards),
                  patch.object(ws, "_runtime", return_value=self.ort),
                  patch.object(v, "_register", return_value="test-version")]:
            p.start()
            self.addCleanup(p.stop)

    def test_same_named_gpu_in_stale_ort_slot_fails_before_open(self):
        self.native.get_providers.return_value = [v.INTEL]
        other = _device(cb.VENDOR_INTEL, 1, "Arc")
        other.device.metadata["LUID"] = "9999"
        self.cards[1] = SimpleNamespace(name="Arc", vendor_id=cb.VENDOR_INTEL, software=False, luid=11)
        self.ort.get_ep_devices.return_value = [other]
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 1)
        self.ort.InferenceSession.assert_not_called()
        self.ort.get_ep_devices.return_value = [self.intel]
        self.assertEqual(ws.device_info(1, self.ort)["LUID"], "11")

    def test_intel_device_remap_during_open_is_rejected(self):
        self.native.get_providers.return_value = [v.INTEL]
        remapped = _device(cb.VENDOR_INTEL, 1, "Arc", ov_device="GPU.1")
        self.ort.get_ep_devices.side_effect = [[self.intel], [remapped]]
        with self.assertRaisesRegex(cb.ComputeUnavailableError, "adapter changed"):
            ws.open_session("m.onnx", 1)

    def test_failed_open_future_does_not_retain_native_session(self):
        import gc
        import weakref
        from concurrent.futures import ThreadPoolExecutor

        references = []

        def open_wrong_provider(*args, **kwargs):
            native = SimpleSession()
            references.append(weakref.ref(native))
            return native

        class SimpleSession:
            def disable_fallback(self):
                pass

            def get_providers(self):
                return ["CPUExecutionProvider"]

        self.ort.InferenceSession = open_wrong_provider
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(ws.open_session, "m.onnx", 1)
        self.assertIsInstance(future.exception(), cb.ComputeUnavailableError)
        gc.collect()
        self.assertEqual(len(references), 1)
        self.assertIsNone(references[0]())

    def test_exact_amd_gpu_and_no_automatic_retry(self):
        self.native.get_providers.return_value = [v.AMD, "CPUExecutionProvider"]
        session = ws.open_session("m.onnx", 2)
        self.addCleanup(session.close)
        self.opts.add_provider_for_devices.assert_called_once_with([self.amd], {"profile": "migraphx", "device_id": "0", "hiprtc_disable_processes": "1"})
        self.ort.InferenceSession.assert_called_once_with("m.onnx", sess_options=self.opts, enable_fallback=False)
        self.native.disable_fallback.assert_called_once()
        self.assertEqual(session.device["LUID"], "12")
        self.assertEqual(session.device["provider"], v.AMD)

    def test_amd_ordinal_may_differ_from_dxgi_and_cannot_be_ignored(self):
        self.opts.get_session_config_entry.side_effect = lambda k: "2" if k.endswith(".device_id") else "migraphx"
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 2)
        self.ort.InferenceSession.assert_not_called()

    def test_amd_cannot_enable_external_compiler(self):
        self.opts.get_session_config_entry.side_effect = lambda k: "migraphx" if k.endswith(".profile") else "0"
        with self.assertRaisesRegex(cb.ComputeUnavailableError, "hiprtc_disable_processes"):
            ws.open_session("m.onnx", 2)
        self.ort.InferenceSession.assert_not_called()
        self.assertNotIn("migraphx-hiprtc-driver.exe", v._AMD_FILES)

    def test_amd_ordinal_must_exist_and_be_unique(self):
        for invalid in ("", "-1", "2.5", "auto", "02"):
            self.amd.ep_metadata["hip_ordinal"] = invalid
            with self.assertRaises(cb.ComputeUnavailableError):
                v.resolve(self.ort, 2)
        other = _device(cb.VENDOR_AMD, 5, "RX")
        other.ep_metadata["hip_ordinal"] = self.amd.ep_metadata["hip_ordinal"] = "0"
        self.ort.get_ep_devices.return_value = [self.amd, other]
        with self.assertRaises(cb.ComputeUnavailableError):
            v.resolve(self.ort, 2)

    def test_amd_policy_must_be_explicit(self):
        self.opts.get_session_config_entry.side_effect = lambda key: "auto"
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 2)
        self.ort.InferenceSession.assert_not_called()

    def test_intel_fp32_pins_hardware_not_auto(self):
        self.native.get_providers.return_value = [v.INTEL]
        session = ws.open_session("m.onnx", 1)
        self.addCleanup(session.close)
        devices, options = self.opts.add_provider_for_devices.call_args.args
        self.assertEqual(devices, [self.intel])
        self.assertEqual(json.loads(options["load_config"]), {"GPU.0": {"INFERENCE_PRECISION_HINT": "f32"}})

    def test_detects_unrelated_or_ambiguous_openvino_devices(self):
        for kind, option in (("CPU", "GPU.0"), ("GPU", "AUTO"), ("GPU", "NPU"), ("GPU", "CPU")):
            self.ort.get_ep_devices.return_value = [_device(cb.VENDOR_INTEL, 1, "Arc", kind, option)]
            with self.subTest(kind=kind, option=option), self.assertRaises(cb.ComputeUnavailableError):
                ws.open_session("m.onnx", 1)
        self.ort.get_ep_devices.return_value = [self.intel, _device(cb.VENDOR_INTEL, 3, "Arc")]
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 1)
        self.ort.InferenceSession.assert_not_called()

    def test_no_nvidia_or_cpu_substitute(self):
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 0)
        for providers in (["CPUExecutionProvider"], [v.INTEL], [v.AMD, "DmlExecutionProvider"], []):
            self.native.get_providers.return_value = providers
            with self.subTest(providers=providers), self.assertRaises(cb.ComputeUnavailableError):
                ws.open_session("m.onnx", 2)

    def test_no_other_ep_when_driver_fails(self):
        self.ort.InferenceSession.side_effect = RuntimeError("failed")
        with self.assertRaises(cb.ComputeUnavailableError):
            ws.open_session("m.onnx", 2)
        self.ort.InferenceSession.assert_called_once()

    def test_amd_is_local_and_complete(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp, patch.object(v.sys, "prefix", tmp):
            root = Path(tmp) / "vendor-ep" / "amd"
            root.mkdir(parents=True)
            for name in v._AMD_FILES:
                (root / name).touch()
            self.assertEqual(v._library(v.AMD), (root / "amdgpu-ep.dll", v._AMD_BUILD))
            for name in v._AMD_FILES:
                with self.subTest(missing=name):
                    path = root / name
                    path.unlink()
                    with self.assertRaises(cb.ComputeUnavailableError) as err:
                        v._library(v.AMD)
                    self.assertIn(name, str(err.exception))
                    path.touch()

    def test_amd_cache_tracks_the_local_bundle(self):
        with patch.object(v, "_register", return_value="local-build"):
            meta, _, _ = v.resolve(self.ort, 2)
        self.assertEqual(meta["version"], "local-build")

    def test_missing_amd_does_not_require_setup_or_block_intel(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp, patch.object(v.sys, "prefix", tmp):
            with self.assertRaises(cb.ComputeUnavailableError):
                v._library(v.AMD)
            self.assertEqual(v._library(v.INTEL)[0].parent, Path(tmp) / "vendor-ep" / "intel")

    def test_cpu_diagnostics_never_load_vendor(self):
        self.native.get_providers.return_value = ["CPUExecutionProvider"]
        s = ws.open_session("x", None)
        self.addCleanup(s.close)
        self.ort.InferenceSession.assert_called_once_with("x", sess_options=self.opts,
                                                         providers=["CPUExecutionProvider"], enable_fallback=False)
        self.ort.get_ep_devices.assert_not_called()

    def test_rmvpe_probe_requires_finite_result_and_checks_adapter(self):
        from tempfile import TemporaryDirectory
        import numpy as np
        from infer.modules.onnx import graph_verification as gv
        session = Mock()
        session.get_inputs.return_value = [SimpleNamespace(name="mel")]
        meta = {"provider": v.INTEL, "version": "1", "LUID": "9"}

        @contextmanager
        def probe(*args):
            yield session, {"device": meta}

        with TemporaryDirectory() as tmp, patch.object(gv, "probe_session", side_effect=probe):
            args = (Path(tmp) / "p.onnx", 5, 6, 1, v.INTEL, "9", "1", Path(tmp))
            session.run.return_value = [np.full((1, 64, 360), np.nan)]
            with self.assertRaises(cb.ComputeUnavailableError):
                wb._probe_pitch(*args)
            session.run.return_value = [np.zeros((1, 64, 360))]
            wb._probe_pitch(*args)
            wb._probe_pitch(*args)
            self.assertEqual(session.run.call_count, 2)
            meta["LUID"] = "12"
            with self.assertRaises(cb.ComputeUnavailableError):
                wb._probe_pitch(args[0], 7, *args[2:])

class OfflineRuntime(TestCase):
    def test_missing_driver_fails_before_registration(self):
        ort = Mock()
        with patch.object(v, "_driver_path", return_value=Path(__file__).parent / "missing.dll"), \
                patch.object(v, "_library", return_value=(Path(__file__).resolve(), "v")), \
                patch.object(v, "_registered", {}), self.assertRaises(cb.ComputeUnavailableError):
            v._register(ort, v.AMD)
        ort.register_execution_provider_library.assert_not_called()

    def test_excludes_driver_and_unlicensed_or_alternate_backends(self):
        self.assertFalse({"amdmlss.dll", "amdhip64_7.dll", "DirectML.dll", "hip-backend.dll"} & set(v._AMD_FILES))
        self.assertTrue({"migraphx_rocmlir.dll", "migraphx_triton.dll", "migraphx_gpu.dll"} <= set(v._AMD_FILES))
        self.assertIn("hipGetDevicePropertiesR0600", v._AMD_IMPORTS)
