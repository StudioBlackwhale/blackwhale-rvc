"""Installation-local channel selection; no shared user/environment switch.

No marker means the unchanged release profile. A development installation must
explicitly name separate durable and disposable roots. Invalid markers fail
closed: development must never silently fall back to production settings.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

MARKER = "rvc-build.json"
LEGACY_DATA_NAME = "NewRVCv2 Realtime Client"


@dataclass(frozen=True)
class InstallationProfile:
    development: bool = False
    data_root: object = None
    cache_root: object = None

    @property
    def name(self):
        return "Blackwhale RVCv2 Client [DEV]" if self.development else "Blackwhale RVCv2 Client"

    @property
    def app_id(self):
        return "StudioBlackwhale.RVCv2.Development" if self.development else "NewRVCv2.RealtimeClient.Custom"

    def data_directory(self, fallback):
        if self.development:
            return _writable(self.data_root)  # Never try the production folder.
        for base in (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"),
                     Path(tempfile.gettempdir())):
            try:
                return _writable(base / LEGACY_DATA_NAME)
            except OSError:
                continue
        return Path(fallback)

    def configure_cache(self):
        if not self.development:
            # Program Files is read-only to standard users. Numba's default
            # module-adjacent cache must not write inside the installation.
            if "NUMBA_CACHE_DIR" not in os.environ:
                root = self.data_directory(Path(tempfile.gettempdir()) / LEGACY_DATA_NAME)
                os.environ["NUMBA_CACHE_DIR"] = str(_writable(root / "cache" / "numba"))
            return
        for name, folder in {
            "TEMP": "temp", "TMP": "temp", "TORCH_HOME": "torch",
            "HF_HOME": "huggingface", "HF_HUB_CACHE": "huggingface/hub",
            "XDG_CACHE_HOME": "xdg", "NUMBA_CACHE_DIR": "numba",
            "TORCH_EXTENSIONS_DIR": "torch-extensions", "CUDA_CACHE_PATH": "cuda",
            "MPLCONFIGDIR": "matplotlib",
        }.items():
            directory = _writable(self.cache_root / folder)
            os.environ[name] = str(directory)
        # tempfile may already have cached the old location before UI import.
        tempfile.tempdir = str(self.cache_root / "temp")


def _writable(directory):
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    probe = path / (".write-test-" + uuid.uuid4().hex)
    try:
        with probe.open("xb"):
            pass
    finally:
        probe.unlink(missing_ok=True)
    return path


def _overlaps(a, b):
    return a == b or a in b.parents or b in a.parents


def load_profile(root):
    root = Path(root).resolve()
    marker = root / MARKER
    if not marker.exists():
        if Path(sys.executable).stem.lower() == "blackwhalervc-dev":
            raise RuntimeError("Development profile is missing; refusing to open release settings.")
        return InstallationProfile()
    data = json.loads(marker.read_text(encoding="utf-8-sig"))
    return profile_from_document(root, data)


def profile_from_document(root, data):
    root = Path(root).resolve()
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("channel") != "development":
        raise ValueError("Invalid development profile: " + str(root / MARKER))
    paths = []
    for key in ("data_root", "cache_root"):
        value = data.get(key)
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise ValueError("Development " + key + " must be an absolute path.")
        path = Path(value).resolve()
        if path.parent == path:
            raise ValueError("A drive root cannot be used for development data.")
        paths.append(path)
    durable, cache = paths
    release = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / LEGACY_DATA_NAME).resolve()
    if any(_overlaps(path, release) or _overlaps(path, root) for path in paths) or _overlaps(durable, cache):
        raise ValueError("Development, cache, program and release data paths must be separate.")
    return InstallationProfile(True, durable, cache)


PROFILE = load_profile(Path(__file__).resolve().parent.parent)
PROFILE.configure_cache()
