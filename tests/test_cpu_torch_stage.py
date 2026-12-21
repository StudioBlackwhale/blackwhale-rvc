"""Verify the separate Windows CPU and CUDA package boundaries without an accelerator."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile


HERE = Path(__file__).resolve().parents[1] / "packaging"


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


cpu = module("prepare_cpu_torch")
manifest = module("payload_manifest")
OFFICIAL_WHEEL_SHA256 = cpu.WHEEL_SHA256


class CpuStageTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp).resolve()
        self.dest = self.root / "stage"
        self.source = self.root / "before"
        self.wheel = self.root / cpu.WHEEL
        runtime = self.source / "runtime"
        site = runtime / cpu.SITE
        for path in [runtime / "python314.dll", runtime / "python.exe",
                     site / cpu.GPU_DIST / "RECORD", site / "torch/lib/cublas64_13.dll",
                     site / "bin/torchrun.exe", site / "bin/torchfrtrace.exe",
                     site / "bin/other.exe", site / "torchaudio/__init__.py"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        checksum = base64.urlsafe_b64encode(hashlib.sha256(b"new").digest()).decode().rstrip("=")
        record = f"torch/lib/torch_cpu.dll,sha256={checksum},3\n{cpu.RECORD},,\n".encode()
        with zipfile.ZipFile(self.wheel, "x") as bundle:
            bundle.writestr("torch/lib/torch_cpu.dll", b"new")
            bundle.writestr(cpu.RECORD, record)
        self.enterContext(patch.object(cpu, "WHEEL_SHA256", cpu.digest(self.wheel)))
        self.enterContext(patch.object(cpu, "RECORD_SHA256", hashlib.sha256(record).hexdigest()))

    def test_prepare_only_replaces_torch(self):
        cpu.prepare(self.source, self.dest, self.wheel)
        site = self.dest / "runtime" / cpu.SITE
        self.assertEqual((site / "torch/lib/torch_cpu.dll").read_bytes(), b"new")
        self.assertTrue((site / "torchaudio/__init__.py").exists())
        self.assertTrue((site / "bin/other.exe").exists())
        self.assertFalse((site / "bin/torchrun.exe").exists())
        self.assertFalse((site / cpu.GPU_DIST).exists())
        self.assertTrue((self.source / "runtime" / cpu.SITE / "torch/lib/cublas64_13.dll").exists())
        cpu.check_for_cuda(self.dest, {"files": []})
        for key in ("torch/lib/cublas64_13.dll", "c10_cuda.dll", "CUDNN64_9.DLL", "nvcuda.dll",
                    "NVJitLink_130_0.dll", "nVperf_host.dll", "x/cuda_fp16.hpp"):
            with self.subTest(key):
                file = site / key
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
                with self.assertRaises(ValueError):
                    cpu.check_for_cuda(self.dest, {"files": []})
                file.unlink()
        with self.assertRaises(ValueError):
            cpu.check_for_cuda(self.dest, {"files": [{"size": 3, "sha256": hashlib.sha256(b"new").hexdigest()}]})
        (site / "torch/lib/torch_cpu.dll").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            cpu.verify_cpu_runtime(self.dest / "runtime")
        with self.assertRaises(ValueError):
            cpu.prepare(self.source, self.dest, self.wheel)

    def test_never_reuse_or_overlap_stages(self):
        for folder in (self.source, self.source / "inner", self.root):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                cpu.prepare(self.source, folder, self.wheel)
        self.wheel.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            cpu.prepare(self.source, self.dest, self.wheel)
        self.assertFalse(self.dest.exists())

    def test_variant_must_match_installed_torch(self):
        cpu.prepare(self.source, self.dest, self.wheel)
        packages = {n: {"name": n, "version": v} for n, v in manifest.PINS["runtime"].items()}
        packages["torch"]["version"] = manifest.TORCH_VARIANTS["cpu"]
        with patch.object(manifest, "_inventory", return_value=packages):
            manifest.runtime_packages(self.dest, "unified", torch_variant="cpu")
            with self.assertRaises(RuntimeError):
                manifest.runtime_packages(self.dest, "unified")
            with self.assertRaises(ValueError):
                manifest.runtime_packages(self.dest, "unified", torch_variant="other")

    def test_locks_differ_only_in_one_torch_row(self):
        for stem in ("runtime-314", "runtime-314-chatterbox"):
            def lines(name):
                text = (HERE / name).read_text(encoding="utf-8").replace("\\\n", " ")
                return [s for s in text.splitlines() if s.strip() and not s.startswith("#")]
            cpu_lines = lines(stem + "-cpu.lock")
            gpu_lines = lines(stem + ".lock")
            self.assertEqual([s for s in cpu_lines if not s.startswith("torch @ ")],
                             [s for s in gpu_lines if not s.startswith("torch @ ")])
            line, = [s for s in cpu_lines if s.startswith("torch @ ")]
            self.assertIn(cpu.WHEEL.replace("+", "%2B"), line)
            self.assertIn("--hash=sha256:" + OFFICIAL_WHEEL_SHA256, line)
            self.assertEqual(manifest.TORCH_VARIANTS["cpu"], "2.15.0+cpu")
            self.assertEqual(manifest.TORCH_VARIANTS["cuda"], "2.15.0+cu132")
