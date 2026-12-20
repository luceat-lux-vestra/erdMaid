#!/usr/bin/env python3
"""Disposable cache probe: transfer only new artifacts, never write Actions cache."""
import argparse
import hashlib
import json
import os
import shutil
import tarfile
from pathlib import Path, PurePosixPath

LIMIT = 16 * 1024 * 1024
ROOTS = {
    "modules": Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle"))
    / "caches/modules-2",
    "platform": Path(".intellijPlatform/productReleases"),
}


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def path_for(key):
    name, *pieces = PurePosixPath(key).parts
    if name not in ROOTS or not pieces or ".." in pieces or key.startswith("/"):
        raise ValueError(f"invalid cache member: {key}")
    root = ROOTS[name].absolute()
    target = root.joinpath(*pieces)
    if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
        raise ValueError(f"non-local cache member: {key}")
    return target


def current():
    result = {}
    for name, root in ROOTS.items():
        for path in root.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"unexpected symlink in cache snapshot: {path}")
            if path.is_file() and not path.name.endswith(".lock") and path.name != "gc.properties":
                result[f"{name}/{path.relative_to(root).as_posix()}"] = digest(path)
    if not any(key.startswith("modules/files-") for key in result):
        raise ValueError("restored dependency files not found")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["snapshot", "pack", "restore"])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    initial = current()
    if args.mode == "snapshot":
        args.manifest.write_text(json.dumps(initial, sort_keys=True) + "\n")
        print(f"Baseline files: {len(initial)}, manifest sha256: {digest(args.manifest)}")
        return
    baseline = json.loads(args.manifest.read_text())
    if not args.archive:
        raise ValueError("--archive is required")
    if args.mode == "pack":
        changed = {key: value for key, value in initial.items() if baseline.get(key) != value}
        total = sum(path_for(key).stat().st_size for key in changed)
        if total > LIMIT:
            raise ValueError(f"cache increment exceeds 16 MiB budget: {total} bytes")
        with tarfile.open(args.archive, "w:gz") as bundle:
            for key in sorted(changed):
                bundle.add(path_for(key), arcname=key, recursive=False)
        print(f"Delta: {len(changed)} files, {total} bytes before compression, sha256: {digest(args.archive)}")
        return
    if initial != baseline:
        raise ValueError("consumer Gradle cache baseline differs from producer; refusing confidence claim")
    with tarfile.open(args.archive, "r:gz") as bundle:
        entries = bundle.getmembers()
        if sum(entry.size for entry in entries) > LIMIT or len({e.name for e in entries}) != len(entries):
            raise ValueError("oversized or duplicated cache increment")
        planned = [(entry, path_for(entry.name)) for entry in entries]
        if not all(entry.isfile() for entry, _ in planned):
            raise ValueError("only regular cache files are allowed")
        for entry, target in planned:
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(entry) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
    print(f"Verified same baseline and restored {len(entries)} dependency delta files")


if __name__ == "__main__":
    main()
