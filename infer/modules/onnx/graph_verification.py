"""Validate cached graphs on the selected adapter before publishing them."""
from collections import Counter
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path

from configs.compute_backend import ComputeUnavailableError
from infer.modules.onnx import vendor_ep, winml_session

_CPU = "CPUExecutionProvider"
_GPU = frozenset(vendor_ep.PROVIDERS.values())


def _identity(device):
    if not device or device.get("provider") not in _GPU:
        raise ComputeUnavailableError("Expected an AMD GPU or Intel OpenVINO provider")
    fields = ("provider", "version", "LUID", "Description", "DeviceId")
    if not all(str(device.get(key) or "").strip() for key in fields):
        raise ComputeUnavailableError("Incomplete ONNX GPU device identity")
    return {key: str(device[key]) for key in fields}


def provider_identity(device_id):
    """Retain the transient LUID while checking workers and reopened sessions."""
    return None if device_id is None else _identity(winml_session.device_info(device_id))


def cache_key(identity):
    """A reboot can rotate LUID. Keep DXGI slot, hardware and provider in the disk key."""
    device = identity.get("device")
    if not device:
        return identity
    return {**identity, "device": {k: v for k, v in device.items() if k != "LUID"}}


def check_device(session, expected):
    if expected is not None and _identity(session.device) != expected:
        raise ComputeUnavailableError("The session opened on a different device")


def verified_nodes(profile_path, provider):
    """A registered provider or a memory copy alone cannot prove GPU computation."""
    if provider not in _GPU or not profile_path:
        raise RuntimeError("Missing vendor GPU profile")
    nodes = Counter()
    for event in json.loads(Path(profile_path).read_text(encoding="utf-8")):
        if event.get("cat") != "Node":
            continue
        args = event.get("args") or {}
        name = args.get("provider")
        if not name:
            continue
        if name not in (provider, _CPU):
            raise RuntimeError(f"Unexpected execution provider in profile: {name}")
        operation = args.get("op_name")
        if operation and not operation.startswith("Memcpy"):
            nodes[name] += 1
    if not nodes[provider]:
        raise RuntimeError(f"No {provider} compute nodes in profile")
    return dict(nodes)


@contextmanager
def probe_session(path, device_id, directory):
    """Run the ordinary session factory and inspect actual placement after close."""
    device = provider_identity(device_id)
    expected = device["provider"] if device else _CPU
    with winml_session.profile_sessions(directory) if device else nullcontext():
        session = winml_session.open_session(path, device_id)
    try:
        providers = session.get_providers()
        if not providers or providers[0] != expected or set(providers) - {expected, _CPU}:
            raise RuntimeError(f"Unexpected execution providers: {providers}")
        check_device(session, device)
        report = {"device": device, "providers": providers}
        yield session, report
    finally:
        session.close()
    if device:
        report["execution_counts"] = verified_nodes(session.profile, expected)
