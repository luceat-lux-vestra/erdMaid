#!/usr/bin/env python3
"""Deterministic exact-anchor inventory for the Track #37 DatabaseTools boundary."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Callable

EXPECTED_IDEA_HOST_TEST_CLASS = "com.algorist.erdmaid.host.DatabaseHostApiPathTest"
EXPECTED_IDEA_HOST_TEST_CASES = (
    "records exact maintained IDEA home for host API inventory",
    "maintained IDEA runtime exposes nonexpanding direct selection preflight symbols",
    "maintained IDEA runtime can invoke quarantined selection symbol",
)
EXPECTED_IDEA_TARGET_EVIDENCE = {
    "product": "IntelliJ IDEA",
    "version": "2026.3",
    "build": "IU-263.7307.200",
    "databasePlugin": "com.intellij.database",
    "databasePluginVersion": "263.7307.200",
}

EXACT_ANCHOR_CLASSES = (
    "com.intellij.database.view.DatabaseContextFun",
    "com.intellij.database.psi.DbElement",
    "com.intellij.database.psi.DbTable",
    "com.intellij.database.psi.DbDataSource",
    "com.intellij.database.psi.DbPsiFacade",
    "com.intellij.database.model.DasDataSource",
    "com.intellij.database.model.DasObject",
    "com.intellij.database.model.ObjectKind",
    "com.intellij.database.model.DasTable",
    "com.intellij.database.model.DasColumn",
    "com.intellij.database.model.DasColumn$Attribute",
    "com.intellij.database.model.DasTypedObject",
    "com.intellij.database.model.DataType",
    "com.intellij.database.types.DasType",
    "com.intellij.database.model.DasConstraint",
    "com.intellij.database.model.DasTableKey",
    "com.intellij.database.model.DasIndex",
    "com.intellij.database.model.DasForeignKey",
    "com.intellij.database.model.DasExternal",
    "com.intellij.database.model.MultiRef",
    "com.intellij.database.model.ModelRelationManager",
    "com.intellij.database.model.ModelRelationManager$ExtraRelation",
    "com.intellij.database.util.DasUtil",
)

API_MARKERS = {
    "containsApiStatusInternalMarker": b"ApiStatus$Internal",
    "containsApiStatusExperimentalMarker": b"ApiStatus$Experimental",
    "containsApiStatusObsoleteMarker": b"ApiStatus$Obsolete",
    "containsDeprecatedMarker": b"java/lang/Deprecated",
}


class InventoryError(RuntimeError):
    """Exact maintained-host evidence could not be established."""


def class_entry(fqcn: str) -> str:
    return fqcn.replace(".", "/") + ".class"


def _database_tools_jars(ide_home: Path) -> list[Path]:
    root = ide_home.resolve()
    plugin_lib = (root / "plugins" / "DatabaseTools" / "lib").resolve()
    if not plugin_lib.is_dir() or not plugin_lib.is_relative_to(root):
        raise InventoryError(f"Expected DatabaseTools lib under pinned IDE: {plugin_lib}")
    jars = sorted(path for path in plugin_lib.rglob("*.jar") if path.is_file())
    if not jars:
        raise InventoryError(f"No DatabaseTools jars found under {plugin_lib}")
    for jar in jars:
        if not jar.resolve().is_relative_to(root):
            raise InventoryError(f"DatabaseTools jar escapes IDE root: {jar}")
    return jars


def _default_javap_runner(jar: Path, fqcn: str) -> str:
    javap = shutil.which("javap")
    if javap is None:
        raise InventoryError("javap executable is not available")
    completed = subprocess.run(
        [javap, "-protected", "-s", "-classpath", str(jar), fqcn],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise InventoryError(
            f"javap failed for {fqcn} in {jar}: exit={completed.returncode}: {detail}"
        )
    signature = completed.stdout.strip()
    if not signature:
        raise InventoryError(f"javap produced empty output for {fqcn} in {jar}")
    return signature


def collect_inventory(
    ide_home: Path,
    *,
    javap_runner: Callable[[Path, str], str] = _default_javap_runner,
) -> dict[str, object]:
    root = ide_home.resolve()
    jars = _database_tools_jars(root)
    anchors = {fqcn: [] for fqcn in EXACT_ANCHOR_CLASSES}
    entries = {class_entry(fqcn): fqcn for fqcn in EXACT_ANCHOR_CLASSES}

    for jar in jars:
        relative_jar = jar.resolve().relative_to(root).as_posix()
        try:
            with zipfile.ZipFile(jar) as archive:
                names = set(archive.namelist())
                for entry, fqcn in entries.items():
                    if entry in names:
                        anchors[fqcn].append((jar, relative_jar, archive.read(entry)))
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            raise InventoryError(f"Could not inspect DatabaseTools jar {jar}: {exc}") from exc

    classes: list[dict[str, object]] = []
    for fqcn in EXACT_ANCHOR_CLASSES:
        found = anchors[fqcn]
        if len(found) != 1:
            raise InventoryError(
                f"Expected exactly one {fqcn} class in DatabaseTools jars, found {len(found)}"
            )
        jar, relative_jar, raw = found[0]
        classes.append(
            {
                "class": fqcn,
                "entry": class_entry(fqcn),
                "jar": relative_jar,
                "markers": {
                    name: marker in raw for name, marker in sorted(API_MARKERS.items())
                },
                "javapProtectedSignature": javap_runner(jar, fqcn),
            }
        )

    return {
        "scope": "pinned-DatabaseTools-exact-host-boundary-anchors",
        "exactAnchors": list(EXACT_ANCHOR_CLASSES),
        "anchorCount": len(classes),
        "anchorClasses": classes,
    }


def write_inventory(path: Path, inventory: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(inventory, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )


def render_log(inventory: dict[str, object]) -> str:
    lines = [
        "Pinned DatabaseTools exact host-boundary anchors:",
        f"anchorCount={inventory['anchorCount']}",
    ]
    for item in inventory["anchorClasses"]:
        assert isinstance(item, dict)
        lines.append(f"CLASS {item['class']} @ {item['jar']}")
        markers = item["markers"]
        assert isinstance(markers, dict)
        lines.append(
            "MARKERS "
            + " ".join(f"{name}={str(value).lower()}" for name, value in sorted(markers.items()))
        )
        lines.append(str(item["javapProtectedSignature"]))
    return "\n".join(lines)


def verify_idea_host_evidence(junit_xml: Path, evidence_dir: Path) -> Path:
    """Require all three passing IDEA host JUnit cases and fresh target evidence."""
    if not junit_xml.is_file():
        raise InventoryError(f"Missing IDEA host JUnit report: {junit_xml}")
    try:
        root = ET.parse(junit_xml).getroot()
    except ET.ParseError as exc:
        raise InventoryError(f"Malformed IDEA host JUnit report {junit_xml}: {exc}") from exc

    suite = root if root.tag == "testsuite" else root.find("testsuite")
    if suite is None:
        raise InventoryError(f"Missing <testsuite> in IDEA host JUnit report: {junit_xml}")
    for counter in ("failures", "errors", "skipped"):
        raw_val = suite.attrib.get(counter, "0")
        try:
            count = int(raw_val)
        except ValueError as exc:
            raise InventoryError(f"Invalid testsuite {counter}={raw_val!r} in {junit_xml}") from exc
        if count != 0:
            raise InventoryError(f"IDEA host JUnit suite reported {counter}={count} in {junit_xml}")

    passing_cases: set[str] = set()
    for case in suite.findall("testcase"):
        if case.attrib.get("classname") != EXPECTED_IDEA_HOST_TEST_CLASS:
            continue
        name = case.attrib.get("name", "").strip()
        if not name:
            raise InventoryError(f"Unnamed testcase in {junit_xml}")
        for bad_tag in ("failure", "error", "skipped"):
            if case.find(bad_tag) is not None:
                raise InventoryError(f"IDEA host test case {name!r} has <{bad_tag}> in {junit_xml}")
        if name in passing_cases:
            raise InventoryError(f"Duplicate IDEA host test case {name!r} in {junit_xml}")
        passing_cases.add(name)

    expected_cases = set(EXPECTED_IDEA_HOST_TEST_CASES)
    if passing_cases != expected_cases:
        missing = sorted(expected_cases - passing_cases)
        unexpected = sorted(passing_cases - expected_cases)
        raise InventoryError(
            f"IDEA host test cases mismatch: missing={missing!r}, unexpected={unexpected!r}"
        )

    idea_home_path = evidence_dir / "idea-home.txt"
    if not idea_home_path.is_file():
        raise InventoryError(f"Missing IDEA home evidence file: {idea_home_path}")
    idea_home_text = idea_home_path.read_text(encoding="utf-8").strip()
    if not idea_home_text:
        raise InventoryError(f"Empty IDEA home evidence file: {idea_home_path}")

    target_evidence_path = evidence_dir / "target-evidence.txt"
    if not target_evidence_path.is_file():
        raise InventoryError(f"Missing IDEA target evidence file: {target_evidence_path}")
    observed_evidence: dict[str, str] = {}
    for line in target_evidence_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            raise InventoryError(f"Malformed target evidence line {line!r} in {target_evidence_path}")
        k, v = line.split("=", 1)
        observed_evidence[k.strip()] = v.strip()

    for key, expected_val in EXPECTED_IDEA_TARGET_EVIDENCE.items():
        actual_val = observed_evidence.get(key)
        if actual_val != expected_val:
            raise InventoryError(
                f"IDEA target evidence mismatch for {key}: expected {expected_val!r}, got {actual_val!r}"
            )
    return Path(idea_home_text)


def main(argv: list[str]) -> int:
    if len(argv) == 3 and not argv[1].startswith("-"):
        ide_home = Path(argv[1])
        output_path = Path(argv[2])
        try:
            inventory = collect_inventory(ide_home)
            write_inventory(output_path, inventory)
            print(render_log(inventory), flush=True)
        except InventoryError as exc:
            print(f"::error::DatabaseTools host API inventory failed: {exc}", file=sys.stderr)
            return 1
        return 0

    parser = argparse.ArgumentParser(description="Verify IDEA host evidence and collect DatabaseTools inventory.")
    parser.add_argument("--verify-idea-junit", required=True, type=Path)
    parser.add_argument("--evidence-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    try:
        args = parser.parse_args(argv[1:])
        ide_home = verify_idea_host_evidence(args.verify_idea_junit, args.evidence_dir)
        inventory = collect_inventory(ide_home)
        write_inventory(args.output, inventory)
        print(render_log(inventory), flush=True)
    except InventoryError as exc:
        print(f"::error::DatabaseTools host API inventory failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
