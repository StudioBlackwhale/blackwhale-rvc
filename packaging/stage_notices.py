"""Render the paired Core/full notices after the sample has been staged."""
import hashlib
import json
from pathlib import Path
import sys


def check_sample(stage):
    base = stage / "rvc_ui_layout_prototype" / "samples"
    rows = json.loads((base / "samples.json").read_text(encoding="utf-8-sig"))["samples"]
    sample, = [entry for entry in rows if entry["id"] == "tsukuyomi-normal1"]
    folder = base / "tsukuyomi"
    if sample["folder"] != folder.name:
        raise ValueError("Unexpected sample folder")
    for filename in (sample["icon"], sample["model"], "ReadMe.txt", "利用規約.txt"):
        path = folder / filename
        if path.parent != folder or not path.is_file() or path.stat().st_size == 0:
            raise ValueError("Incomplete sample or missing terms")
    with (folder / sample["model"]).open("rb") as model:
        if hashlib.file_digest(model, "sha256").hexdigest() != sample["sha256"]:
            raise ValueError("Invalid Tsukuyomi model")


def render(stage):
    check_sample(stage)
    bundled = (stage / "assets" / "chatterbox").is_dir()
    notices = (
        ("install-notice.txt", "docs/INSTALL-NOTICE.txt",
         "Offline Chatterbox Multilingual v3 is included." if bundled else
         "This Core package needs the matching Chatterbox add-on for offline Text to RVC."),
        ("README-KO.txt", "README-KO.txt",
         "오프라인 음성 합성용 Chatterbox 다국어 모델이 포함되어 있습니다." if bundled else
         "본체에는 Chatterbox가 없습니다. Text to RVC를 쓰려면 같은 버전의 Chatterbox 추가팩을 설치하세요."),
    )
    for template, destination, sentence in notices:
        text = Path(__file__).with_name(template).read_text(encoding="utf-8-sig")
        if text.count("{{CHATTERBOX}}") != 1:
            raise ValueError(f"Invalid template {template}")
        (stage / destination).write_text(text.replace("{{CHATTERBOX}}", sentence),
                                         encoding="utf-8", newline="\r\n")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
