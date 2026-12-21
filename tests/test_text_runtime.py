"""The external TTS worker owns its process and resolves its adapter locally."""
import json
import os
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from configs import compute_backend as cb
from tts_bridge import child_environment, synthesis_device
from tts_runner import load, select_device


class TextRuntimeTests(unittest.TestCase):
    def test_child_isolated_without_changing_host(self):
        host = {'BLACKWHALE_RUNTIME': 'dml', cb.ENV_BACKEND: cb.WINDOWS_ML,
                'BLACKWHALE_RUNTIME_LAYOUT': 'compat', cb.ENV_FORCE_FP32: '1', cb.ENV_GPU: '{}',
                'BLACKWHALE_DML_ORT_DEVICE': '2', 'BLACKWHALE_RUNTIME_HOP': '1',
                cb.ENV_WINML_DEVICE: '1', cb.ENV_BLOCKED: 'unavailable',
                cb.ENV_ACTUAL: 'unavailable', 'PYTHONPATH': 'unwanted', 'PYTHONHOME': 'unwanted',
                'RVC_CUDA_GRAPH_AUTO': '1', 'RVC_CUDA_GRAPH': '1'}
        with patch.dict(os.environ, host, clear=True):
            env = child_environment(Path('engines'), Path('job'))
            self.assertTrue(host.keys().isdisjoint(env))
            self.assertEqual('1', env['HF_HUB_OFFLINE'])
            self.assertEqual(host, dict(os.environ))

    def test_user_mask_and_explicit_graph_override_survive(self):
        with patch.dict(os.environ, {'CUDA_VISIBLE_DEVICES': '2', 'RVC_CUDA_GRAPH': '0'}, clear=True):
            env = child_environment(Path('engines'), Path('job'))
            self.assertEqual(('2', '0'), (env['CUDA_VISIBLE_DEVICES'], env['RVC_CUDA_GRAPH']))

    def test_cpu_windows_ml_and_cpu_fallback_do_not_probe_cuda(self):
        for host in ({cb.ENV_BACKEND: cb.CPU}, {cb.ENV_BACKEND: cb.WINDOWS_ML},
                     {cb.ENV_BACKEND: cb.CUDA, cb.ENV_ACTUAL: cb.CPU}):
            with self.subTest(host=host), patch.dict(os.environ, host, clear=True):
                self.assertEqual('cpu', select_device(None, synthesis_device()))

    def test_blocked_runtime_does_not_start_tts(self):
        with patch.dict(os.environ, {cb.ENV_BLOCKED: 'broken'}, clear=True):
            with self.assertRaises(cb.ComputeUnavailableError):
                synthesis_device()

    def test_cuda_matches_selected_ordinal_in_child(self):
        gpu = {'name': 'Test GPU', 'ordinal': 1}
        host = {cb.ENV_BACKEND: cb.CUDA, cb.ENV_GPU: json.dumps(gpu)}
        with patch.dict(os.environ, host, clear=True):
            request = synthesis_device()
        torch = Mock()
        torch.cuda.is_available.return_value = True
        torch.cuda.device_count.return_value = 3
        torch.cuda.get_arch_list.return_value = ['sm_89']
        torch.cuda.get_device_capability.return_value = (8, 9)
        torch.cuda.get_device_name.side_effect = ['Other', 'TEST gpu', 'Test GPU']
        self.assertEqual('cuda', select_device(torch, request))
        torch.cuda.set_device.assert_called_once_with(2)

    def test_worker_skips_incompatible_first_adapter_on_automatic_cuda(self):
        torch = Mock()
        cuda = torch.cuda
        cuda.is_available.return_value = True
        cuda.device_count.return_value = 2
        cuda.get_arch_list.return_value = ['sm_75', 'sm_86']
        cuda.get_device_capability.side_effect = lambda i: [(6, 1), (8, 9)][i]
        with patch.dict(os.environ, {cb.ENV_BACKEND: cb.CUDA}, clear=True):
            request = synthesis_device()
        self.assertEqual('cuda', select_device(torch, request))
        cuda.set_device.assert_called_once_with(1)
        cuda.set_device.reset_mock()
        cuda.get_arch_list.return_value = ['sm_90']
        with self.assertRaises(RuntimeError):
            select_device(torch, request)
        cuda.set_device.assert_not_called()
        cuda.get_arch_list.return_value = []
        self.assertEqual('cuda', select_device(torch, {}))
        cuda.set_device.assert_called_once_with(0)

    def test_single_incompatible_gpu_never_starts_synthesis(self):
        from tts_runner import DEVICE_ERROR, run_worker
        torch = Mock()
        cuda = torch.cuda
        cuda.is_available.return_value = True
        cuda.device_count.return_value = 1
        cuda.get_device_name.return_value = 'Older'
        cuda.get_device_capability.return_value = (6, 1)
        cuda.get_arch_list.return_value = ['sm_89']
        for selection in ({'backend': 'auto'}, {'backend': 'cuda'},
                          {'backend': 'cuda', 'gpu': {'name': 'Older', 'ordinal': 0}}):
            with self.subTest(selection=selection), patch(
                    'tts_runner.synthesize', side_effect=lambda req, *_: select_device(torch, req['compute'])):
                self.assertEqual(run_worker({'engine': 'chatterbox', 'compute': selection},
                                            'unused.wav'), DEVICE_ERROR)
        cuda.set_device.assert_not_called()

    def test_selected_ordinal_cannot_switch_to_another_compatible_gpu(self):
        torch = Mock()
        cuda = torch.cuda
        cuda.is_available.return_value = True
        cuda.device_count.return_value = 2
        cuda.get_device_name.return_value = 'Same name'
        cuda.get_device_capability.side_effect = lambda i: [(8, 9), (6, 1)][i]
        cuda.get_arch_list.return_value = ['sm_86']
        request = {'backend': 'cuda', 'gpu': {'name': 'Same name', 'ordinal': 1}}
        with self.assertRaises(RuntimeError):
            select_device(torch, request)
        cuda.set_device.assert_not_called()
        cuda.get_device_capability.assert_called_once_with(1)
        cuda.get_arch_list.return_value = ['sm_61']
        self.assertEqual('cuda', select_device(torch, request))
        cuda.set_device.assert_called_once_with(1)

    def test_explicit_cuda_or_missing_adapter_never_silently_falls_back(self):
        torch = Mock()
        torch.cuda.is_available.return_value = False
        with self.assertRaises(RuntimeError):
            select_device(torch, {'backend': 'cuda'})
        torch.cuda.is_available.return_value = True
        torch.cuda.device_count.return_value = 1
        torch.cuda.get_device_name.return_value = 'Other'
        with self.assertRaises(RuntimeError):
            select_device(torch, {'backend': 'cuda', 'gpu': {'name': 'Missing'}})
        torch.cuda.set_device.assert_not_called()

    def test_chatterbox_loads_on_cpu_then_moves_only_to_the_selected_gpu(self):
        torch = Mock()
        torch.cuda.is_available.return_value = True
        torch.cuda.device_count.return_value = 2
        torch.cuda.get_arch_list.return_value = ['sm_89']
        torch.cuda.get_device_capability.return_value = (8, 9)
        torch.cuda.get_device_name.side_effect = ['Other', 'Selected']
        torch.cuda.current_device.return_value = 1
        mtl = Mock()
        factory = mtl.ChatterboxMultilingualTTS.from_local
        model = factory.return_value
        selection = {'backend': 'cuda', 'gpu': {'name': 'Selected', 'ordinal': 0}}
        request = dict(engine='chatterbox', compute=selection, model='local', language='ko',
                       text='가', reference='ref.wav', expression=.7)
        with patch.dict(sys.modules, {'torch': torch, 'chatterbox.mtl_tts': mtl}):
            load(request)
        torch.cuda.set_device.assert_called_once_with(1)
        factory.assert_called_once_with('local', 'cpu', t3_model='v3')
        self.assertEqual(model.device, 'cuda:1')
        for part in (model.t3, model.ve, model.s3gen, model.conds):
            part.to.assert_called_once_with('cuda:1')
        model.prepare_conditionals.assert_called_once_with('ref.wav', exaggeration=.7)

    def test_chatterbox_cpu_does_not_query_or_move_to_cuda(self):
        torch, mtl = Mock(), Mock()
        factory = mtl.ChatterboxMultilingualTTS.from_local
        request = dict(engine='chatterbox', compute={'backend': 'cpu'}, model='local',
                       language='ko', text='가', reference='')
        with patch.dict(sys.modules, {'torch': torch, 'chatterbox.mtl_tts': mtl}):
            load(request)
        factory.assert_called_once_with('local', 'cpu', t3_model='v3')
        self.assertFalse(torch.cuda.mock_calls)
        self.assertFalse(factory.return_value.mock_calls)

    def test_legacy_requests_keep_auto_selection(self):
        torch = Mock()
        torch.cuda.device_count.return_value = 1
        torch.cuda.get_arch_list.return_value = ['sm_89']
        torch.cuda.get_device_capability.return_value = (8, 9)
        for available, expected in [(False, 'cpu'), (True, 'cuda')]:
            torch.cuda.is_available.return_value = available
            self.assertEqual(expected, select_device(torch, {}))
