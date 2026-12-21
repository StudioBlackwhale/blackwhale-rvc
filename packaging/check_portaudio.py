"""Check the exact PortAudio build before signing a release."""
import argparse
import json
from pathlib import Path

DLL = "runtime/lib/site-packages/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll"
WINDOWS = "ec080194f01e4095c7fb43dbd7ed05af922c5b34295056a9ff56782741d65481"
ASIO = "c75f5e0de4d4efc6ab36e17aafa63910e4d8533dc068b631a5dbdd13833a5d2b"
GPL_ASIO = "194d8a1f52f86221802318372791d6da4e17d81d8aa2be17fd31c794434d5632"
GPL_NOTICE = "licenses/audio/PortAudio-ASIO-GPL.txt"
GPL_NOTICE_SHA256 = "b5244070e5e0fdf7f28e19443c77cfcd9525ee392b806d6d149d2fc663c46a03"


def check_audio(files, *, asio_confirmed=False):
    normalized = {k.replace("\\", "/").casefold(): v.lower() for k, v in files.items()}
    if len(normalized) != len(files):
        raise ValueError("Duplicate manifest entry")
    approved = (WINDOWS, ASIO, GPL_ASIO)
    candidates = [(k, v) for k, v in normalized.items()
                  if v in approved or ("portaudio" in k and k.endswith(".dll"))]
    if len(candidates) != 1 or candidates[0][0] != DLL:
        raise ValueError("Missing, misplaced or extra PortAudio library")
    digest = candidates[0][1]
    if digest == ASIO and not asio_confirmed:
        raise ValueError("Use the reviewed Windows or GPLv3 build, or confirm redistribution rights for the legacy ASIO SDK 2.3 build before signing.")
    if digest == GPL_ASIO and normalized.get(GPL_NOTICE.casefold()) != GPL_NOTICE_SHA256:
        raise ValueError(f"Missing or changed PortAudio notice: {GPL_NOTICE}")
    if digest not in approved:
        raise ValueError("Unreviewed PortAudio library")
    return digest


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("--asio-confirmed", action="store_true")
    args = p.parse_args()
    rows = json.loads(args.manifest.read_bytes())
    files = {row["path"]: row["sha256"] for row in rows}
    if len(rows) != len(files):
        raise ValueError("Duplicate manifest entry")
    print("Reviewed PortAudio:", check_audio(files, asio_confirmed=args.asio_confirmed))
