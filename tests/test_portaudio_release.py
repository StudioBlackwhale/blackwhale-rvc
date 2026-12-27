"""Offline release checks. No installers are created or signed."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "packaging"), *sys.path]):
    import check_portaudio as audio
    import source_delivery as delivery


class PortAudioReleaseTests(unittest.TestCase):
    def test_legacy_permission_only_applies_to_the_legacy_binary(self):
        self.assertEqual(audio.check_audio({audio.DLL: audio.WINDOWS}), audio.WINDOWS)
        with self.assertRaisesRegex(ValueError, "confirm redistribution"):
            audio.check_audio({audio.DLL: audio.ASIO})
        self.assertEqual(audio.check_audio({audio.DLL: audio.ASIO}, asio_confirmed=True), audio.ASIO)
        with self.assertRaisesRegex(ValueError, "Unreviewed"):
            audio.check_audio({audio.DLL: "0" * 64}, asio_confirmed=True)

    def test_gpl_build_needs_a_matching_notice_and_no_switch(self):
        files = {audio.DLL.replace("/", "\\").upper(): audio.GPL_ASIO.upper()}
        with self.assertRaisesRegex(ValueError, "notice"):
            audio.check_audio(files, asio_confirmed=True)
        with self.assertRaisesRegex(ValueError, "notice"):
            audio.check_audio({**files, audio.GPL_NOTICE: "0" * 64})
        files[audio.GPL_NOTICE] = audio.GPL_NOTICE_SHA256
        self.assertEqual(audio.check_audio(files), audio.GPL_ASIO)
        for extra in ({audio.DLL: audio.GPL_ASIO}, {"extra.dll": audio.GPL_ASIO},
                      {"other/libportaudio.dll": "0" * 64}, {audio.GPL_NOTICE.lower(): "0" * 64}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                audio.check_audio({**files, **extra}, asio_confirmed=True)

    def test_source_subset_matches_reviewed_index(self):
        source = "portaudio/build.py"
        data = b"example"
        index = f"{hashlib.sha256(data).hexdigest()}  {source}\n".encode()
        good = {delivery.PORTAUDIO_INDEX: index, source: data}
        with tempfile.TemporaryDirectory() as folder, patch.object(
                delivery, "PORTAUDIO_SHA256", hashlib.sha256(index).hexdigest()):
            archive = Path(folder) / delivery.AUDIO
            for changed in ({}, {source: data}, {delivery.PORTAUDIO_INDEX: index},
                            {**good, "portaudio/extra": data}, {**good, source.upper(): data},
                            {**good, source: b"wrong"}, {**good, delivery.PORTAUDIO_INDEX: index + b"\n"},
                            good):
                with self.subTest(changed=changed):
                    with zipfile.ZipFile(archive, "w") as z:
                        z.writestr("other-component/file", data)
                        for name, content in changed.items():
                            z.writestr(name, content)
                    if changed == good:
                        delivery.check_portaudio_sources(archive)
                    else:
                        with self.assertRaises(ValueError):
                            delivery.check_portaudio_sources(archive)

    def test_either_wrapper_can_require_the_audio_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sums = {}
            for name in delivery.NAMES:
                with zipfile.ZipFile(root / name, "w") as z:
                    z.writestr("file", b"fixture")
                sums[name] = delivery.digest(root / name)
            (root / delivery.INDEX).write_text("".join(f"{v}  {k}\n" for k, v in sums.items()))
            notice = {"path": audio.GPL_NOTICE, "sha256": audio.GPL_NOTICE_SHA256}
            standard, gpl = root / "windows.json", root / "gpl.json"
            for path, dll in [(standard, audio.WINDOWS), (gpl, audio.GPL_ASIO)]:
                path.write_text(json.dumps([notice, {"path": audio.DLL, "sha256": dll}]))
            scripts = root / "packaging"
            build = root / "build_package.ps1"
            build.write_bytes(b"release-file-filter")
            files = {audio.GPL_NOTICE: audio.GPL_NOTICE_SHA256, build.name: delivery.digest(build)}
            for name in delivery.RELEASE_SCRIPTS:
                script = scripts / name
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_bytes(b"fixture")
                files["packaging/" + name] = delivery.digest(script)
            with patch.object(delivery, "HERE", scripts), patch.object(
                    delivery, "verify_application", return_value={"files": files, "stage": [audio.GPL_NOTICE]}):
                self.assertEqual(delivery.check_sources(root, manifests=[standard, standard]), sums)
                with patch.dict(files, {build.name: "0" * 64}), self.assertRaisesRegex(ValueError, "selection"):
                    delivery.check_sources(root, manifests=[standard, standard])
                stale = root / "stale.json"
                stale.write_text(json.dumps(json.loads(standard.read_text()) + [
                    {"path": "infer/modules/uvr5/vr.py", "sha256": "a" * 64}]))
                with self.assertRaisesRegex(ValueError, "outside the release source inventory"):
                    delivery.check_sources(root, manifests=[standard, stale])
                with patch.dict(files, {audio.GPL_NOTICE: "0" * 64}), self.assertRaisesRegex(ValueError, "notice"):
                    delivery.check_sources(root)
                for manifests in ([], [standard, gpl], [gpl, standard], [gpl, gpl]):
                    with self.subTest(manifests=manifests), self.assertRaisesRegex(ValueError, "PortAudio source"):
                        delivery.check_sources(root, manifests=manifests, asio_confirmed=True)
