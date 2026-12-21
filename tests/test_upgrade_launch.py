"""Exercise the release launcher in a synthetic folder, without starting the UI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.base_prefix)
FILES = ('python314.dll', 'python314.zip', 'vcruntime140.dll', 'vcruntime140_1.dll')


class LaunchOrderTests(unittest.TestCase):
    def test_guard_precedes_runtime_and_argument_dispatch(self):
        text = (ROOT / 'packaging/Launcher.cs').read_text(encoding='utf-8-sig')
        guard = text.index('if (!UpgradeReady(root))')
        for marker in ('string runtime =', 'LoadLibraryEx(dll', 'command.AddRange(args)'):
            self.assertLess(guard, text.index(marker))
        self.assertNotIn('UpgradeReady', (ROOT / 'tools/DevLauncher.cs').read_text(encoding='utf-8-sig'))


@unittest.skipUnless(os.name == 'nt' and all((PYTHON / f).is_file() for f in FILES),
                     'Requires the embedded Windows 3.14 runtime')
class UpgradeLaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.app = Path(tmp.name).resolve() / '한글 경로' / 'RVC Client'
        cls.folder = cls.app.with_name(cls.app.name + '.upgrade-4.0')
        cls.state = cls.folder / 'state.json'
        runtime = cls.app / 'runtime'
        runtime.mkdir(parents=True)
        for name in FILES:
            shutil.copyfile(PYTHON / name, runtime / name)
        (runtime / 'python314._pth').write_text('python314.zip\n.\n', encoding='ascii')
        compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        subprocess.run([compiler, '/nologo', '/codepage:65001', '/define:BLACKWHALE_UNIFIED',
                        '/target:winexe', '/platform:x64', '/reference:System.Windows.Forms.dll',
                        '/reference:System.Runtime.Serialization.dll', '/out:BlackwhaleRVC.exe',
                        ROOT / 'packaging/Launcher.cs', ROOT / 'packaging/LauncherText.cs'],
                       cwd=cls.app, check=True, timeout=60,
                       creationflags=subprocess.CREATE_NO_WINDOW)

    def setUp(self):
        self.folder.mkdir()
        self.addCleanup(shutil.rmtree, self.folder)

    def run_probe(self, expected):
        # Exit 73 proves Python actually ran. No app.py, user data or installed runtime is used.
        result = subprocess.run([self.app / 'BlackwhaleRVC.exe', '-I', '-B', '-S', '-c',
                                 'raise SystemExit(73)'], cwd=self.app.parent,
                                env=dict(os.environ, LOCALAPPDATA=str(self.folder / 'local')),
                                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stderr

    def test_update_warning_uses_saved_language_then_install_language(self):
        marker = self.app / 'install-language.json'
        marker.write_text(json.dumps({'language': 'de_DE'}), encoding='utf-8-sig')
        self.addCleanup(marker.unlink)
        saved = self.folder / 'local' / 'NewRVCv2 Realtime Client' / 'ui_state.json'
        saved.parent.mkdir(parents=True)
        saved.write_text(json.dumps({'language': 'es_ES', 'other': [True, None]}), encoding='utf-8')
        self.assertIn(b'carpeta', self.run_probe(31))
        for invalid in ('{', 'null', '{"language":"not_supported"}'):
            saved.write_text(invalid, encoding='utf-8')
            self.assertIn(b'Wiederherstellungsordner', self.run_probe(31))

    def record(self, phase, root=None):
        value = dict(root=str(root or self.app), phase=phase, attempt='a' * 24,
                     old='0' * 64, new='1' * 64, preserved_sha256='2' * 64)
        self.state.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding='utf-8')

    def test_normal_launch_does_not_leave_bytecode(self):
        self.record('committed')
        runtime = self.app / 'runtime'
        (runtime / 'probe_cache.py').write_text('ok=True\n', encoding='ascii')
        result = subprocess.run([self.app / 'BlackwhaleRVC.exe', '-c',
                                 'import sys, probe_cache; assert probe_cache.ok and sys.dont_write_bytecode'],
                                cwd=self.app.parent, capture_output=True, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((runtime / '__pycache__').exists())

    def test_fresh_install_and_completed_transaction(self):
        self.folder.rmdir()
        try:
            self.run_probe(73)
        finally:
            self.folder.mkdir()
        for phase in ('committed', 'rolled_back'):
            with self.subTest(phase=phase):
                self.record(phase)
                self.run_probe(73)

    def test_incomplete_unknown_or_mismatched_transaction(self):
        for phase in ('preparing', 'prepared', 'rolling_back', 'recovering', 'unknown'):
            with self.subTest(phase=phase):
                self.record(phase)
                self.run_probe(31)
        self.record('committed', self.app.parent)
        self.run_probe(31)

    def test_unreadable_or_corrupt_transaction(self):
        self.run_probe(31)  # Missing journal in an existing transaction directory.
        for data in (b'', b'{', b'null', b'{"phase":"committed"}', b' ' * 16385):
            with self.subTest(length=len(data)):
                self.state.write_bytes(data)
                self.run_probe(31)


if __name__ == '__main__':
    unittest.main()
