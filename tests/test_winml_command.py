import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from tools.convert_winml_file import options


class WindowsMLFileCommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = [self.root / s for s in ("원본.wav", "모델.pth", "기존.index")]
        for item in self.files:
            item.touch()
        self.out = self.root / "결과.wav"
        self.cmd = [str(self.files[0]), str(self.files[1]), str(self.out),
                    "--cache", str(self.root / "cache"), "--device-id", "0", "--pitch", "14"]

    def reject(self, args):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            options(args)
        self.assertEqual(2, exc.exception.code)

    def test_preserve_explicit_file_parameters(self):
        args = options(self.cmd + ["--index", str(self.files[2]), "--index-rate", ".25",
                                   "--rms-mix", ".85", "--input-denoise"])
        self.assertEqual((14, .25, .85, True, False),
                         (args.pitch, args.index_rate, args.rms_mix, args.input_denoise, args.output_denoise))
        self.assertEqual(args.index, self.files[2])
        self.assertFalse(self.out.exists())

    def test_refuses_existing_file(self):
        self.out.write_bytes(b"unchanged")
        self.reject(self.cmd)
        self.assertEqual(b"unchanged", self.out.read_bytes())

    def test_no_implicit_pitch_adapter_or_index(self):
        self.reject(self.cmd[:-2])
        self.reject(self.cmd[:-4] + self.cmd[-2:])
        for flags in (["--index-rate", ".25"], ["--index", str(self.files[2])],
                      ["--protect", "nan"], ["--rms-mix", "1.1"]):
            self.reject(self.cmd + flags)
