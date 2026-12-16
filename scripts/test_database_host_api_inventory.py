#!/usr/bin/env python3

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from database_host_api_inventory import (
    EXACT_ANCHOR_CLASSES,
    EXPECTED_IDEA_HOST_TEST_CASES,
    EXPECTED_IDEA_HOST_TEST_CLASS,
    EXPECTED_IDEA_TARGET_EVIDENCE,
    InventoryError,
    class_entry,
    collect_inventory,
    verify_idea_host_evidence,
)


def _write_jar(path: Path, entries: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


class DatabaseHostApiInventoryTests(unittest.TestCase):
    def _ide(self, root: Path) -> Path:
        ide = root / "IDE"
        (ide / "plugins" / "DatabaseTools" / "lib").mkdir(parents=True)
        return ide

    def _anchor_entries(self) -> dict[str, bytes]:
        return {class_entry(fqcn): b"class-bytes" for fqcn in EXACT_ANCHOR_CLASSES}

    def test_exact_anchor_inventory_is_ordered_and_records_markers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ide = self._ide(Path(temp))
            entries = self._anchor_entries()
            entries[class_entry("com.intellij.database.psi.DbDataSource")] = (
                b"class-bytes ApiStatus$Internal"
            )
            _write_jar(ide / "plugins" / "DatabaseTools" / "lib" / "database.jar", entries)

            inventory = collect_inventory(
                ide,
                javap_runner=lambda _jar, fqcn: f"signature:{fqcn}",
            )

            classes = [item["class"] for item in inventory["anchorClasses"]]
            self.assertEqual(list(EXACT_ANCHOR_CLASSES), classes)
            self.assertEqual(len(EXACT_ANCHOR_CLASSES), inventory["anchorCount"])
            data_source = next(
                item for item in inventory["anchorClasses"]
                if item["class"] == "com.intellij.database.psi.DbDataSource"
            )
            self.assertTrue(data_source["markers"]["containsApiStatusInternalMarker"])

    def test_missing_anchor_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ide = self._ide(Path(temp))
            entries = self._anchor_entries()
            entries.pop(class_entry(EXACT_ANCHOR_CLASSES[0]))
            _write_jar(ide / "plugins" / "DatabaseTools" / "lib" / "database.jar", entries)

            with self.assertRaisesRegex(InventoryError, "found 0"):
                collect_inventory(ide, javap_runner=lambda _jar, fqcn: f"signature:{fqcn}")

    def test_duplicate_anchor_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ide = self._ide(Path(temp))
            _write_jar(
                ide / "plugins" / "DatabaseTools" / "lib" / "a.jar",
                self._anchor_entries(),
            )
            _write_jar(
                ide / "plugins" / "DatabaseTools" / "lib" / "b.jar",
                {class_entry(EXACT_ANCHOR_CLASSES[0]): b"duplicate"},
            )

            with self.assertRaisesRegex(InventoryError, "found 2"):
                collect_inventory(ide, javap_runner=lambda _jar, fqcn: f"signature:{fqcn}")

    def test_corrupt_jar_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ide = self._ide(Path(temp))
            (ide / "plugins" / "DatabaseTools" / "lib" / "broken.jar").write_bytes(b"not-a-zip")

            with self.assertRaisesRegex(InventoryError, "Could not inspect"):
                collect_inventory(ide, javap_runner=lambda _jar, fqcn: f"signature:{fqcn}")

    def test_javap_failure_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            ide = self._ide(Path(temp))
            _write_jar(
                ide / "plugins" / "DatabaseTools" / "lib" / "database.jar",
                self._anchor_entries(),
            )

            def fail(_jar: Path, fqcn: str) -> str:
                raise InventoryError(f"javap failed for {fqcn}")

            with self.assertRaisesRegex(InventoryError, "javap failed"):
                collect_inventory(ide, javap_runner=fail)

    def _write_idea_evidence(
        self,
        root: Path,
        *,
        cases: tuple[str, ...] = EXPECTED_IDEA_HOST_TEST_CASES,
        skipped_case: str | None = None,
        target_overrides: dict[str, str] | None = None,
    ) -> tuple[Path, Path]:
        junit_xml = root / "TEST-com.algorist.erdmaid.host.DatabaseHostApiPathTest.xml"
        case_nodes = []
        for name in cases:
            if name == skipped_case:
                case_nodes.append(
                    f'  <testcase name="{name}" classname="{EXPECTED_IDEA_HOST_TEST_CLASS}" time="0.01"><skipped/></testcase>'
                )
            else:
                case_nodes.append(
                    f'  <testcase name="{name}" classname="{EXPECTED_IDEA_HOST_TEST_CLASS}" time="0.10"/>'
                )
        skipped_attr = "1" if skipped_case else "0"
        junit_xml.write_text(
            f'<testsuite name="{EXPECTED_IDEA_HOST_TEST_CLASS}" tests="{len(cases)}" skipped="{skipped_attr}" failures="0" errors="0">\n'
            + "\n".join(case_nodes)
            + "\n</testsuite>\n",
            encoding="utf-8",
        )
        evidence_dir = root / "evidence"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        ide = self._ide(root)
        (evidence_dir / "idea-home.txt").write_text(f"{ide}\n", encoding="utf-8")
        target = dict(EXPECTED_IDEA_TARGET_EVIDENCE)
        if target_overrides:
            target.update(target_overrides)
        (evidence_dir / "target-evidence.txt").write_text(
            "\n".join(f"{k}={v}" for k, v in target.items()) + "\n",
            encoding="utf-8",
        )
        return junit_xml, evidence_dir

    def test_verify_idea_host_evidence_accepts_three_passing_cases(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            junit_xml, evidence_dir = self._write_idea_evidence(Path(temp))
            resolved = verify_idea_host_evidence(junit_xml, evidence_dir)
            self.assertEqual(Path(temp) / "IDE", resolved)

    def test_verify_idea_host_evidence_rejects_missing_case(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            junit_xml, evidence_dir = self._write_idea_evidence(
                Path(temp),
                cases=EXPECTED_IDEA_HOST_TEST_CASES[:2],
            )
            with self.assertRaisesRegex(InventoryError, "missing="):
                verify_idea_host_evidence(junit_xml, evidence_dir)

    def test_verify_idea_host_evidence_rejects_skipped_case(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            junit_xml, evidence_dir = self._write_idea_evidence(
                Path(temp),
                skipped_case=EXPECTED_IDEA_HOST_TEST_CASES[1],
            )
            with self.assertRaisesRegex(InventoryError, "skipped=1"):
                verify_idea_host_evidence(junit_xml, evidence_dir)

    def test_verify_idea_host_evidence_rejects_target_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            junit_xml, evidence_dir = self._write_idea_evidence(
                Path(temp),
                target_overrides={"build": "IU-999.0.0"},
            )
            with self.assertRaisesRegex(InventoryError, "mismatch for build"):
                verify_idea_host_evidence(junit_xml, evidence_dir)


if __name__ == "__main__":
    unittest.main(verbosity=2)
