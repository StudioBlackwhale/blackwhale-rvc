"""Generate a verified optional Chatterbox delta from the paired release manifests."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat

SITE = "runtime/Lib/site-packages/"
NOTICES = {"README-KO.txt", "docs/INSTALL-NOTICE.txt"}
ANCHORS = ["BlackwhaleRVC.exe", "runtime/python314.dll", "runtime/python.exe",
           "runtime/python314._pth", "rvc_ui_layout_prototype/tts_bridge.py",
           "rvc_ui_layout_prototype/tts_runner.py", "rvc_ui_layout_prototype/text_mode.py",
           "rvc_ui_layout_prototype/window_chrome.py", "rvc_ui_layout_prototype/app_environment.py",
           SITE + "torch/version.py"]


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(path):
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    result = {}
    keys = set()
    for row in rows:
        name = row["path"]
        require(name and "\\" not in name and ":" not in name and
                all(x and x not in (".", "..") and x.rstrip(". ") == x for x in name.split("/"))
                and name.casefold() not in keys and re.fullmatch("[a-f0-9]{64}", row["sha256"])
                and isinstance(row["size"], int) and row["size"] >= 0, name)
        keys.add(name.casefold())
        result[name] = row
    return result


def plan(full, core, approved):
    require(core.keys() <= full.keys(), "Core has unexpected content")
    extra = {k: v for k, v in full.items() if k not in core}
    require(extra == approved and len(extra) == 978, "Unexpected add-on delta")
    require({k for k in core if full[k] != core[k]} == NOTICES, "Core and full build differ")
    roots = {"assets/chatterbox", "licenses/chatterbox"}
    for name in extra:
        require(re.fullmatch(r"[a-zA-Z0-9_ +./-]+", name), name)
        if name.startswith(SITE):
            roots.add(SITE + name[len(SITE):].split("/")[0])
        else:
            require(name.startswith(("assets/chatterbox/", "licenses/chatterbox/")), name)
    require(len(roots) == 39, "Unexpected number of add-on roots")
    folded = tuple(k.casefold() + "/" for k in roots)
    require(not any((k.casefold() + "/").startswith(folded) for k in core), "Shared root")
    anchors = ANCHORS + [k for k in core if re.fullmatch(
        SITE + r"(torch|numpy|safetensors|scipy|torchaudio|transformers)-[^/]+\.dist-info/METADATA", k)]
    require(len(anchors) == 16 and set(anchors) <= core.keys(), "Missing guards")
    return extra, sorted(roots), anchors


def prepare(args):
    full, core, approved = map(inventory, (args.full, args.core, args.approved))
    require(digest(args.approved) == args.approved_sha, "Unverified add-on reference")
    extra, roots, anchors = plan(full, core, approved)
    def verify(item):
        stage, row = item
        target = stage / row["path"]
        require(target.is_file() and target.resolve() == target and
                not (getattr(target.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and target.stat().st_size == row["size"] and digest(target) == row["sha256"], str(target))
    todo = [(args.stage, row) for row in extra.values()]
    todo += [(tree, records[k]) for tree, records in [(args.stage, full), (args.base, core)]
             for k in anchors + sorted(NOTICES)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(verify, todo))
    for root in roots:
        require(not (args.base / root).exists() and not (args.base / root).is_symlink(), root)
    args.output.mkdir(parents=True, exist_ok=False)
    def write(name, lines):
        (args.output / name).write_text("\n".join(lines) + "\n", encoding="utf-8-sig" if name.endswith(".iss") else "utf-8", newline="\r\n")
    write("addon-manifest.json", [json.dumps(list(extra.values()), ensure_ascii=False, indent=2)])
    write("core-guards.json", [json.dumps(dict(base=digest(args.full), core=digest(args.core),
        files=[core[k] for k in anchors], new_folders=roots), ensure_ascii=False, indent=2)])
    lines = []
    for k, row in extra.items():
        path = PureWindowsPath(k)
        lines.append(f"""Source: "{{#Payload}}\\{path}"; DestDir: "{{app}}\\{path.parent}"; Flags: onlyifdoesntexist; BeforeInstall: BeforeCopy('{path}'); AfterInstall: VerifyCopy('{path}', '{row["sha256"]}')""")
    lines.append('Source: "{#Input}\\seal.txt"; DestDir: "{tmp}"; Flags: deleteafterinstall ignoreversion; AfterInstall: FinishFiles')
    write("seal.txt", [digest(args.output / "addon-manifest.json")])
    write("files.iss", lines)
    write("core.iss", [f"  if not HashOK(Folder, '{PureWindowsPath(p)}', '{core[p]['sha256']}') then Exit;" for p in anchors])
    write("free.iss", [f"  if not Absent(Folder + '\\{PureWindowsPath(p)}') then Exit;" for p in roots])
    print(f"{len(extra)} verified add-on files, {len(roots)} roots, {len(anchors)} core anchors")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ("full", "core", "approved", "stage", "base", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--approved-sha", required=True)
    prepare(parser.parse_args())
