"""Online setup must stay a single verified install flow with a resumable payload."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "packaging"
SPEC = importlib.util.spec_from_file_location("online_packer", PACK / "online" / "pack_release.py")
packer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packer)


def read(name):
    return (PACK / name).read_text(encoding="utf-8-sig")


class OnlineSetupTest(unittest.TestCase):
    def test_release_reconstructs_the_inno_slice(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            data = bytes(range(256)) * 8192 + b"short last part"
            source = root / "Blackwhale-RVCv2-Client-4.0-Setup-1.bin"
            source.write_bytes(data)
            out = root / "release"
            args = packer.make_parser().parse_args([
                "--repo", "team/app", "--tag", "v4.0.0", "--part-mib", "1",
                "--file", f"setup={source}", "--output", str(out),
            ])
            catalog = json.loads(packer.build(args).read_text(encoding="utf-8"))
            group, = catalog["packages"]
            self.assertEqual(group["id"], "setup")
            item, = group["files"]
            self.assertEqual(item["path"], source.name)
            self.assertEqual(item["size"], len(data))
            self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(len(item["parts"]), 3)
            joined = bytearray()
            for n, part in enumerate(item["parts"], 1):
                name = f"bw-0001-{n:04d}-{part['sha256']}.part"
                self.assertEqual(part["url"], f"https://github.com/team/app/releases/download/v4.0.0/{name}")
                block = (out / "assets" / name).read_bytes()
                self.assertEqual(len(block), part["size"])
                self.assertEqual(hashlib.sha256(block).hexdigest(), part["sha256"])
                joined.extend(block)
            self.assertEqual(joined, data)
            with self.assertRaises(FileExistsError):
                packer.build(args)

    def test_no_floating_or_external_asset_url(self):
        for repo, tag in (("team/app", "latest"), ("team/app", "../v4.0.0"),
                          ("https://example.invalid/org/app", "v4.0.0")):
            with self.subTest(repo=repo, tag=tag), self.assertRaises(ValueError):
                packer.release_url(repo, tag)

    def test_one_install_action_prepares_then_runs_the_engine(self):
        wizard = read("SetupWizard.cs")
        action = wizard.split("async void StartInstall()", 1)[1].split("void Install()", 1)[0]
        self.assertLess(action.index("if(!await PrepareOnline())return;"), action.index("Task.Run((Action)Install)"))
        self.assertIn("OnlineSetup.Release(installed)", action)
        self.assertIn("InstalledClient.Unchanged", wizard.split("async Task<bool> PrepareOnline()", 1)[1])
        self.assertIn("engine=Process.Start(start)", wizard)
        self.assertIn("OnlineSetup.ReadBlock", wizard)
        self.assertIn("OnlineSetup.SetWorker", read("SetupAdmin.cs"))
        self.assertNotIn("WebRequest", read("SetupAdmin.cs"))

    def test_embedded_catalog_has_a_single_pinned_inno_stream(self):
        core = read("OnlineSetup.cs")
        for invariant in ("data.packages.Length!=1", "files.Length!=1", "file.path!=SliceName",
                          "file.size!=SetupPayloadInfo.SliceBytes", 'GetManifestResourceStream("slice.sha256")',
                          'Path.Combine(home,"assets",name)', "if(workerInput!=null)throw"):
            self.assertIn(invariant, core)
        self.assertIn("if ($SingleSlice -and !$online.Count)", read("compile_installer.ps1"))
        self.assertIn("/define:ONLINE_SETUP", read("build_setup_wizard.ps1"))
        self.assertIn("--part-mib 1024", read("online/OnlineBuild.ps1"))
        self.assertIn("request.AddRange(offset)", read("online/WebTransfer.cs"))


if __name__ == "__main__":
    unittest.main()
