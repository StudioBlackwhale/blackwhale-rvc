import argparse
import os
import re
import sys
import json
from pathlib import Path
from multiprocessing import cpu_count

import torch

from tools.cuda_graph import configure_cuda_graph
from configs import compute_backend

try:
    import intel_extension_for_pytorch as ipex  # pylint: disable=import-error, unused-import

    if torch.xpu.is_available():
        from infer.modules.ipex import ipex_init

        ipex_init()
except Exception:  # pylint: disable=broad-exception-caught
    pass
import logging

logger = logging.getLogger(__name__)


version_config_list = [
    "v1/32k.json",
    "v1/40k.json",
    "v1/48k.json",
    "v2/48k.json",
    "v2/32k.json",
]


def cuda_memory_gib(total_memory: int) -> int:
    """Use the engine's VRAM estimate for precision and chunk sizes."""
    return int(total_memory / (1024 ** 3) + 0.4)


def should_force_fp32(gpu_name: str, capability: tuple, gpu_mem: int) -> bool:
    """Automatic compatibility rules shared with the standalone waveform loader."""
    if capability[0] < 7 or (gpu_mem is not None and gpu_mem <= 4):
        return True
    # A memory suffix such as "RTX 4060 Ti 16GB" is not a GTX 16-series model.
    return re.search(r"\bGTX\s*16\d{2}(?!\d)", gpu_name or "", re.IGNORECASE) is not None


def requested_cuda_index(request, cuda):
    """Resolve the startup selection without changing the current CUDA device."""
    if request.gpu:
        names = [cuda.get_device_name(i) for i in range(cuda.device_count())]
        return compute_backend.match_device(names, request.gpu)
    if request.backend == compute_backend.CUDA and cuda.device_count() > 1:
        # Keep the engine's first-device diagnostic when no architecture qualifies.
        return compute_backend.first_compatible_cuda(cuda) or 0
    return 0


def singleton_variable(func):
    def wrapper(*args, **kwargs):
        if not wrapper.instance:
            wrapper.instance = func(*args, **kwargs)
        return wrapper.instance

    wrapper.instance = None
    return wrapper


@singleton_variable
class Config:
    def __init__(self):
        compute_backend.ensure_available()
        self.device = "cuda:0"
        self.is_half = True
        self.use_jit = False
        self.n_cpu = 0
        self.gpu_name = None
        self.json_config = self.load_config_json()
        self.gpu_mem = None
        (
            self.python_cmd,
            self.listen_port,
            self.iscolab,
            self.noparallel,
            self.noautoopen,
        ) = self.arg_parse()
        # [BETA] Backend, GPU and precision chosen at startup (configs/compute_backend.py).
        # Nothing published means the behaviour before that feature.
        self.compute = compute_backend.request_from_environment()
        self.instead = ""
        self.preprocess_per = 3.7
        try:
            self.x_pad, self.x_query, self.x_center, self.x_max = self.device_config()
        except compute_backend.ComputeUnavailableError:
            raise
        except Exception as exc:
            if self.compute.backend == compute_backend.CUDA:
                compute_backend.fail_compute(str(exc))
            raise
        self.cuda_graph = configure_cuda_graph(self.device)
        logger.info(
            "CUDA Graph %s on %s",
            "enabled" if self.cuda_graph else "disabled",
            self.device,
        )

    @staticmethod
    def load_config_json() -> dict:
        d = {}
        for config_file in version_config_list:
            # Realtime inference only needs a per-process configuration. The
            # installed defaults remain readable in machine-wide installations.
            root = Path(__file__).resolve().parent
            p = root / 'inuse' / config_file
            if not p.is_file():
                p = root / config_file
            with p.open("r") as f:
                d[config_file] = json.load(f)
        return d

    @staticmethod
    def arg_parse() -> tuple:
        exe = sys.executable or "python"
        parser = argparse.ArgumentParser()
        parser.add_argument("--port", type=int, default=7865, help="Listen port")
        parser.add_argument("--pycmd", type=str, default=exe, help="Python command")
        parser.add_argument("--colab", action="store_true", help="Launch in colab")
        parser.add_argument(
            "--noparallel", action="store_true", help="Disable parallel processing"
        )
        parser.add_argument(
            "--noautoopen",
            action="store_true",
            help="Do not open in browser automatically",
        )
        cmd_opts = parser.parse_args()

        cmd_opts.port = cmd_opts.port if 0 <= cmd_opts.port <= 65535 else 7865

        return (
            cmd_opts.pycmd,
            cmd_opts.port,
            cmd_opts.colab,
            cmd_opts.noparallel,
            cmd_opts.noautoopen,
        )

    # has_mps is only available in nightly pytorch (for now) and MasOS 12.3+.
    # check `getattr` and try it for compatibility
    @staticmethod
    def has_mps() -> bool:
        if not torch.backends.mps.is_available():
            return False
        try:
            torch.zeros(1).to(torch.device("mps"))
            return True
        except Exception:
            return False

    @staticmethod
    def has_xpu() -> bool:
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return True
        else:
            return False

    def use_fp32_config(self):
        for config_file in version_config_list:
            self.json_config[config_file]["train"]["fp16_run"] = False
            logger.info("use fp32 in memory: " + config_file)
        self.preprocess_per = 3.0
        logger.info("overwrite preprocess_per to %d" % (self.preprocess_per))

    @staticmethod
    def cuda_arch_list() -> list:
        try:
            return torch.cuda.get_arch_list()
        except Exception:
            return []

    @staticmethod
    def cuda_capability_token(device_index: int) -> str:
        major, minor = torch.cuda.get_device_capability(device_index)
        return f"sm_{major}{minor}"

    cuda_arch_supported = staticmethod(compute_backend.cuda_arch_supported)

    @staticmethod
    def cuda_device_smoke_test(device: str) -> tuple:
        try:
            x = torch.ones(8, device=device, dtype=torch.float32)
            y = (x * 2).sum()
            if str(device).startswith("cuda"):
                torch.cuda.synchronize(device)
            value = float(y.item())
            if value != 16.0:
                return False, "CUDA kernel returned %r instead of 16.0" % value
            return True, value
        except Exception as exc:
            return False, str(exc)

    should_force_fp32 = staticmethod(should_force_fp32)

    def cuda_device_index(self) -> int:
        index = requested_cuda_index(self.compute, torch.cuda)
        if index is None:
            compute_backend.fail_compute("Selected CUDA GPU is unavailable: " + self.compute.gpu.get("name", ""))
        return index

    def device_config(self) -> tuple:
        if self.compute.backend == compute_backend.WINDOWS_ML:
            # Torch only hosts preprocessing. HuBERT, pitch and the synthesizer
            # run in ONNX Runtime sessions on the selected adapter.
            index = compute_backend.winml_device_id()
            self.compute = compute_backend.request_from_environment()
            self.device = self.instead = "cpu"
            self.gpu_name = self.compute.gpu["name"]
            self.is_half = self.use_jit = False
            self.use_fp32_config()
            self.n_cpu = self.n_cpu or cpu_count()
            os.environ[compute_backend.ENV_ACTUAL] = compute_backend.WINDOWS_ML
            logger.info("ONNX GPU on DXGI adapter %d (%s) with CPU FP32 preprocessing", index, self.gpu_name)
            return 1, 6, 38, 41
        use_cuda = self.compute.backend in (None, compute_backend.CUDA)
        if use_cuda and torch.cuda.is_available():
            chosen = self.cuda_device_index()
            # Keep implicit current-device consumers (audio, CUDA Graph) on the same adapter.
            self.device = "cuda:%d" % chosen
            if torch.cuda.current_device() != chosen:
                torch.cuda.set_device(chosen)
            if not self.compute.backend and self.has_xpu():
                self.device = self.instead = "xpu:0"
                self.is_half = True
            i_device = int(self.device.split(":")[-1])
            self.gpu_name = torch.cuda.get_device_name(i_device)
            capability = torch.cuda.get_device_capability(i_device)
            capability_token = self.cuda_capability_token(i_device)
            arch_list = self.cuda_arch_list()
            self.gpu_mem = cuda_memory_gib(torch.cuda.get_device_properties(i_device).total_memory)
            if not self.cuda_arch_supported(capability, arch_list):
                ok = False
                detail = "No compatible CUDA architecture for %s (%s), build: %s" % (
                    self.gpu_name, capability_token, ",".join(arch_list))
            else:
                ok, detail = self.cuda_device_smoke_test(self.device)
            if not ok:
                if self.compute.backend == compute_backend.CUDA:
                    compute_backend.fail_compute(str(detail))
                logger.warning(
                    "CUDA device %s (%s, %s) failed smoke test: %s. Falling back to CPU.",
                    self.device,
                    self.gpu_name,
                    capability_token,
                    detail,
                )
                self.device = self.instead = "cpu"
                self.is_half = False
                self.use_fp32_config()
                self.gpu_mem = None
            elif self.should_force_fp32(self.gpu_name, capability, self.gpu_mem):
                logger.info(
                    "Found GPU %s (%s), force to fp32 for compatibility",
                    self.gpu_name,
                    capability_token,
                )
                self.is_half = False
                self.use_fp32_config()
            else:
                logger.info(
                    "Found GPU %s (%s), CUDA arch list: %s",
                    self.gpu_name,
                    capability_token,
                    ",".join(arch_list) if arch_list else "unknown",
                )
            if self.gpu_mem is not None and self.gpu_mem <= 4:
                self.preprocess_per = 3.0
        elif use_cuda and not self.compute.backend and self.has_mps():
            logger.info("No supported Nvidia GPU found")
            self.device = self.instead = "mps"
            self.is_half = False
            self.use_fp32_config()
        else:
            if self.compute.backend == compute_backend.CUDA:
                compute_backend.fail_compute("CUDA is not available")
            logger.info("No supported Nvidia GPU found")
            self.device = self.instead = "cpu"
            self.is_half = False
            self.use_fp32_config()

        if self.compute.force_fp32 and self.is_half:
            logger.info("Half precision disabled by the FP32 setting")
            self.is_half = False
            self.use_fp32_config()

        if self.n_cpu == 0:
            self.n_cpu = cpu_count()

        if self.is_half:
            # 6G显存配置
            x_pad = 3
            x_query = 10
            x_center = 60
            x_max = 65
        else:
            # 5G显存配置
            x_pad = 1
            x_query = 6
            x_center = 38
            x_max = 41

        if self.gpu_mem is not None and self.gpu_mem <= 4:
            x_pad = 1
            x_query = 5
            x_center = 30
            x_max = 32
        if self.instead:
            logger.info(f"Use {self.instead} instead")
        if self.compute.backend:
            os.environ[compute_backend.ENV_ACTUAL] = str(self.device).split(":")[0]
        logger.info(
            "Half-precision floating-point: %s, device: %s"
            % (self.is_half, self.device)
        )
        return x_pad, x_query, x_center, x_max
