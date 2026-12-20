"""Path classification does not require a running GUI, Windows or a GPU."""
import importlib.util
from pathlib import Path, PureWindowsPath
import unittest
from unittest.mock import Mock

SCRIPT = Path(__file__).resolve().parents[1] / 'packaging' / 'verify_runtime_origin.py'
SPEC = importlib.util.spec_from_file_location('verify_runtime_origin', SCRIPT)
origin = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(origin)


class RuntimeOriginTests(unittest.TestCase):
    host = PureWindowsPath('E:/staging/BlackwhaleRVC-Dev.exe')
    runtime = host.parent / 'runtime'
    windows = PureWindowsPath('C:/Windows')
    program_data = PureWindowsPath('C:/ProgramData')

    def classify(self, path):
        return origin.image_origin(PureWindowsPath(path), self.host, self.runtime, self.windows, self.program_data)

    def test_both_launchers_disable_inherited_runtime_switches(self):
        root = SCRIPT.parents[1]
        for launcher in ('tools/DevLauncher.cs', 'packaging/Launcher.cs'):
            with self.subTest(launcher=launcher):
                source = (root / launcher).read_text(encoding='utf-8-sig')
                self.assertIn('"python314.dll"', source)
                self.assertNotIn('"python312.dll"', source)
                self.assertNotIn('"runtime-dml"', source)
                self.assertIn('SetEnvironmentVariable("BLACKWHALE_RUNTIME", null)', source)
                self.assertIn('SetEnvironmentVariable("BLACKWHALE_RUNTIME_LAYOUT", "unified")', source)

    def test_cpu_and_dynamic_plugin_api_are_sufficient_before_device_selection(self):
        ort = Mock()
        self.assertEqual(origin.check_onnx_runtime(ort, ['CPUExecutionProvider']), [])
        self.assertTrue(origin.check_onnx_runtime(ort, ['CPUExecutionProvider', 'DmlExecutionProvider']))
        ort.get_ep_devices.assert_not_called()
        ort.register_execution_provider_library.assert_not_called()
        self.assertTrue(origin.check_onnx_runtime(ort, ['OpenVINOExecutionProvider']))
        ort.SessionOptions.add_provider_for_devices = None
        self.assertTrue(origin.check_onnx_runtime(ort, ['CPUExecutionProvider']))

    def test_main_host_and_embedded_runtime(self):
        self.assertEqual(self.classify(self.host), 'host')
        self.assertEqual(self.classify('e:/STAGING/RUNTIME/Lib/site-packages/torch/lib/torch_cpu.dll'), 'runtime')
        paths = [self.host.parent, self.runtime, self.runtime / 'python314.zip']
        self.assertEqual(origin.check_host(self.host, self.runtime, self.runtime, paths), [])

    def test_unknown_root_or_alternate_interpreter_rejected(self):
        for path in ('E:/staging/runtime-dml/python312.dll', 'E:/staging/runtime2/x.pyd',
                     'C:/Windows/System32/python39.dll', 'C:/Windows/System32/torch_cpu.dll',
                     'C:/Windows/System32/onnxruntime.dll', 'C:/WindowsOld/x.dll',
                     'D:/dev/.venv/Lib/site-packages/qt6core.dll', 'D:/personal/MpOAV.dll'):
            with self.subTest(path=path):
                self.assertEqual(self.classify(path), 'external')

    def test_windows_driver_store_and_specific_defender_platform_image(self):
        self.assertEqual(self.classify('C:/Windows/System32/kernel32.dll'), 'windows')
        self.assertEqual(self.classify('C:/Windows/System32/DriverStore/vendor/a.dll'), 'driver_store')
        base = self.program_data / 'Microsoft/Windows Defender/Platform/4.18.26100.4-0'
        self.assertEqual(self.classify(base / 'MpOAV.dll'), 'defender_platform')
        self.assertEqual(self.classify(base / 'Other.dll'), 'external')

    def test_inherited_search_path_and_wrong_host_rejected(self):
        check = origin.check_host
        other = self.runtime.with_name('runtime-dml')
        self.assertTrue(check(self.host, self.runtime, self.runtime, [other]))
        self.assertTrue(check(self.host, self.runtime, other, [self.runtime]))
        self.assertTrue(check(self.runtime / 'python.exe', self.runtime, self.runtime, [self.runtime]))


if __name__ == '__main__':
    unittest.main()
