"""Automatic ONNX GPU probing and model aliases, with no physical hardware required."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from configs import compute_backend as cb
from infer.modules.onnx import vendor_ep, winml_session


AMD = cb.Adapter("AMD Radeon RX 6800", cb.VENDOR_AMD, 16 << 30, False, 20)
INTEL = cb.Adapter("Intel UHD", cb.VENDOR_INTEL, 128 << 20, False, 21)
SOFT = cb.Adapter("software", 0, 0, True)


def provider(card, slot):
    info = dict(Description=card.name, LUID=str(card.luid), DxgiAdapterNumber=str(slot))
    hardware = SimpleNamespace(type="GPU", vendor_id=card.vendor_id, device_id=123, metadata=info)
    return SimpleNamespace(ep_name=vendor_ep.PROVIDERS[card.vendor_id], device=hardware,
                           ep_metadata=dict(ov_device="GPU.0", hip_ordinal="0", arch="gfx1100"))


class AutoChoice(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ))
        self.addCleanup(cb.take_failure)
        self.cards = [SOFT, INTEL, AMD]
        self.enterContext(patch.object(cb, "enumerate_adapters", return_value=self.cards))
        self.enterContext(patch.object(cb, "winml_available", return_value=True))
        self.ort = Mock()
        self.ort.OrtHardwareDeviceType.GPU = "GPU"
        self.ort.get_ep_devices.return_value = [provider(INTEL, 1)]
        self.runtime = self.enterContext(patch.object(winml_session, "_runtime", return_value=self.ort))
        self.register = self.enterContext(patch.object(vendor_ep, "_register", return_value="1"))

    def select(self, mode=cb.AUTO, gpu=None):
        cb.save_preference(self.data, cb.Preference(mode, gpu, True))
        plan = cb.plan_startup(self.data, self.data)
        cb.apply_environment(plan)
        return plan

    def test_unsupported_discrete_card_yields_to_verified_integrated_gpu_once(self):
        plan = self.select()
        self.assertEqual(plan.winml_device, 2)
        self.runtime.assert_not_called()
        self.assertNotIn(cb.ENV_WINML_PROBE, cb.launch_environment())
        self.assertEqual(cb.winml_device_id(), 1)
        self.assertEqual([c.args[1] for c in self.register.call_args_list],
                         [vendor_ep.AMD, vendor_ep.INTEL])
        self.assertEqual(cb.winml_device_id(), 1)
        self.assertEqual(self.register.call_count, 2)
        self.assertNotIn(cb.ENV_WINML_PROBE, os.environ)
        self.assertEqual(os.environ[cb.ENV_WINML_DEVICE], "1")
        self.assertEqual(cb.request_from_environment(dict(os.environ)),
                         cb.Request(cb.WINDOWS_ML, {"name": INTEL.name, "ordinal": 0}, True))
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.AUTO, None, True))
        self.assertIsNone(cb.take_failure())
        self.ort.InferenceSession.assert_not_called()

    def test_explicit_gpu_including_pinned_auto_is_never_replaced(self):
        for mode in (cb.AUTO, cb.WINDOWS_ML, "directml"):
            with self.subTest(mode=mode):
                self.select(mode, {"name": AMD.name, "ordinal": 0})
                self.assertEqual(cb.winml_device_id(), 2)
                with self.assertRaises(cb.ComputeUnavailableError):
                    winml_session.device_info(2)
                self.assertEqual(cb.winml_device_id(), 2)
        self.assertEqual([c.args[1] for c in self.register.call_args_list], [vendor_ep.AMD] * 3)

    def test_provider_support_takes_priority_over_gpu_name(self):
        card = AMD._replace(name="Future GPU")
        self.cards[2] = card
        self.ort.get_ep_devices.return_value.append(provider(card, 2))
        self.select()
        self.assertEqual(cb.winml_device_id(), 2)
        self.register.assert_called_once_with(self.ort, vendor_ep.AMD)

    def test_unsupported_twin_preserves_dxgi_slot_and_ordinal(self):
        second = AMD._replace(luid=22, dedicated_memory=8 << 30)
        self.cards[:] = [AMD, SOFT, second]
        self.ort.get_ep_devices.return_value = [provider(second, 2)]
        self.select()
        self.assertEqual(cb.winml_device_id(), 2)
        self.assertEqual(cb.request_from_environment().gpu["ordinal"], 1)

    def test_unavailable_providers_do_not_select_cpu(self):
        self.ort.get_ep_devices.return_value = []
        self.select()
        with self.assertRaises(cb.ComputeUnavailableError):
            cb.winml_device_id()
        self.assertEqual(cb.active_backend(), cb.WINDOWS_ML)
        self.assertEqual(cb.load_preference(self.data).mode, cb.AUTO)

    def test_changed_luid_during_probe_cannot_be_published(self):
        self.select()
        with patch.object(winml_session, "device_info", return_value={"LUID": "999"}):
            with self.assertRaises(cb.ComputeUnavailableError):
                cb.winml_device_id()
        self.assertEqual(cb.actual_backend(), "unavailable")

    def test_single_candidate_uses_normal_preparation_without_extra_probe(self):
        self.cards[:] = [SOFT, INTEL]
        self.select()
        self.assertEqual(cb.winml_device_id(), 1)
        self.runtime.assert_not_called()

    def test_config_and_settings_hint_use_confirmed_adapter(self):
        import compute_dialog
        from configs import config
        self.select()
        view = SimpleNamespace(_winml_available=True, _adapters=self.cards,
                               _initial=cb.load_preference(self.data), _backend=Mock(return_value=cb.WINDOWS_ML),
                               gpu_combo=SimpleNamespace(currentData=lambda: None, currentIndex=lambda: 0))
        self.assertIsNone(compute_dialog.ComputeDialog._winml_vendor(view))
        cls = next(c.cell_contents for c in config.Config.__closure__ if isinstance(c.cell_contents, type))
        with patch.object(sys, "argv", ["test"]):
            item = cls()
        self.assertEqual(item.gpu_name, INTEL.name)
        self.assertEqual(item.compute.gpu["name"], INTEL.name)
        self.assertEqual(compute_dialog.ComputeDialog._winml_vendor(view), cb.VENDOR_INTEL)
        self.assertIn("OpenVINO", compute_dialog.summary(self.data))


class VoiceRates(unittest.TestCase):
    def checkpoint(self, alias, rate):
        options = [None] * 18
        options[12], options[-1] = [rate // 100], alias
        return {"version": "v2", "f0": 1, "config": options,
                "weight": {"emb_g.weight": SimpleNamespace(shape=(4, 256))}}

    def test_realtime_and_file_export_share_normalization(self):
        import torch
        from infer.modules.onnx import realtime_runtime, synthesis_probe
        for alias, rate in [("32k", 32000), ("40000", 40000), ("48K", 48000), (48000, 48000)]:
            model = self.checkpoint(alias, rate)
            with self.subTest(alias=alias), patch.object(torch, "load", return_value=model), \
                    patch.object(synthesis_probe, "SynthesizerTrnMs768NSFsid") as net:
                config, weights = realtime_runtime._checkpoint("voice.pth")
                self.assertEqual(config[-1], rate)
                self.assertEqual(config[-3], 4)
                self.assertIs(weights, model["weight"])
                # Stop at the constructor, before allocating any synthesizer weights.
                net.side_effect = StopIteration
                with self.assertRaises(StopIteration):
                    synthesis_probe.make_synthesis_probe("voice.pth", None, None)
                net.assert_called_once_with(*config, is_half=False)

    def test_alias_does_not_relax_upsampling_or_allowed_rate_checks(self):
        from infer.modules.onnx import winml_voice
        for alias, rate in (("48K", 40000), ("44100", 44100), ("bad", 32000)):
            with self.subTest(alias=alias), patch.object(winml_voice.torch, "load",
                                                        return_value=self.checkpoint(alias, rate)):
                with self.assertRaises(ValueError):
                    winml_voice.read_checkpoint("voice.pth")
