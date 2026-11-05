"""Restore the two bundled gzip assets without network access or model calls."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parent


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def local_path(name):
    path = ROOT / name
    if Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError(f"Invalid asset path: {name}")
    if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
        raise ValueError(f"Asset path leaves the repository: {name}")
    return path


def main():
    for asset in json.loads((ROOT / "assets.json").read_text(encoding="utf-8")):
        archive = local_path(asset["archive"])
        target = local_path(asset["path"])
        if digest(archive) != asset["archive_sha256"]:
            raise ValueError(f"Archive SHA-256 mismatch: {asset['archive']}")
        if target.exists():
            if target.stat().st_size != asset["bytes"] or digest(target) != asset["sha256"]:
                raise ValueError(f"Existing asset differs; left unchanged: {asset['path']}")
            print(f"Verified: {asset['path']}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".asset-") as tmp:
            restored = Path(tmp) / "restored"
            with gzip.open(archive, "rb") as source, restored.open("wb") as output:
                shutil.copyfileobj(source, output)
            if restored.stat().st_size != asset["bytes"] or digest(restored) != asset["sha256"]:
                raise ValueError(f"Restored asset SHA-256 mismatch: {asset['path']}")
            # A hard link publishes atomically and refuses to overwrite an existing file.
            os.link(restored, target)
        print(f"Restored and verified: {asset['path']}")


if __name__ == "__main__":
    main()
