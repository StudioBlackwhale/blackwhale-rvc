"""Create one verified, uncompressed ZIP64 download containing Inno's wrapper and slice."""
import argparse
import hashlib
from pathlib import Path
import zipfile


def checksum(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def build(wrapper, data, output, expected):
    if (wrapper.suffix.lower() != ".exe" or data.name != wrapper.stem + "-1.bin"
            or output.suffix.lower() != ".zip" or output.stem != wrapper.stem):
        raise ValueError("Unexpected wrapper, slice or archive filename")
    with wrapper.open("rb") as executable:
        hashes = {wrapper.name: checksum(executable), data.name: expected.strip().lower()}
    if output.exists():
        raise FileExistsError(output)
    # Windows fails rename on an existing target. Never expose an incomplete
    # ZIP under the final download name, including when digest verification fails.
    temporary = output.with_name(output.name + ".partial")
    if temporary.exists():
        raise FileExistsError(temporary)
    # The wrapper checks this same slice hash again before each install.
    with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for file in (wrapper, data):
            archive.write(file, file.name)
    with zipfile.ZipFile(temporary) as archive:
        if archive.namelist() != list(hashes):
            raise ValueError("Unexpected archive contents")
        for name, sha in hashes.items():
            with archive.open(name) as stream:
                if checksum(stream) != sha:
                    raise ValueError(f"Archived checksum mismatch for {name}")
    temporary.rename(output)
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("wrapper", "data", "output", "data_hash"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    hashes = build(args.wrapper, args.data, args.output, args.data_hash.read_text("ascii"))
    print("Verified ZIP members", hashes)


if __name__ == "__main__":
    main()
