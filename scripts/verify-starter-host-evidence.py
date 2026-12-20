#!/usr/bin/env python3
"""Check exact packaged-plugin Starter markers against the selected IDE fixture."""
import argparse
from collections import Counter
from pathlib import Path
import re

PREFIX = "ERDMAID_E2E_PLUGIN"


def read_manifest(path: Path) -> dict[str, str]:
    manifest: dict[str, str] = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if not sep or not value or key in manifest:
            raise ValueError("invalid or duplicate Starter manifest field")
        manifest[key] = value
    products = manifest.get("ide_products", "").split(",")
    if len(products) < 2 or len(set(products)) != len(products) or not all(
        re.fullmatch(r"[A-Z]{2,4}", product) for product in products
    ):
        raise ValueError("invalid or duplicate Starter IDE products")
    if not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", manifest.get("ide_release", "")):
        raise ValueError("invalid Starter IDE release")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", manifest.get("fixture_revision", "")):
        raise ValueError("invalid Starter fixture revision")
    return manifest


def check_log(manifest: dict[str, str], log: Path) -> None:
    version = manifest["plugin_version"]
    fixture = manifest["fixture_revision"]
    expected = Counter(
        f"{PREFIX} id=com.algorist.erdmaid version={version} fixture_revision={fixture} product={product}"
        for product in manifest["ide_products"].split(",")
    )
    with log.open() as lines:
        observed = Counter(line.rstrip("\n").lstrip() for line in lines if PREFIX in line)
    if observed != expected:
        raise ValueError("expected exactly one matching packaged-plugin marker for each configured Starter IDE")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("manifest", "log"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("log", type=Path, nargs="?")
    args = parser.parse_args()
    if args.mode == "log" and args.log is None:
        parser.error("log mode requires a log path")
    try:
        manifest = read_manifest(args.manifest)
        if args.mode == "log":
            check_log(manifest, args.log)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"Starter evidence rejected: {exc}\n")


if __name__ == "__main__":
    main()
