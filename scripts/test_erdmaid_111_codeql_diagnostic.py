import json
import re
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from erdmaid_111_codeql_diagnostic import (
    REPO, OLD, NEW, SUITE, exact_event, overlay, production_paths, run_query_suite, verified_java, verify_coverage,
)


class DiagnosticContract(unittest.TestCase):
    def test_exact_main_first_manual_run(self):
        event = {"GITHUB_REPOSITORY": REPO, "GITHUB_REF": "refs/heads/main",
                 "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
                 "GITHUB_SHA": "a" * 40}
        self.assertEqual(exact_event(event), "a" * 40)
        for key, invalid in (("GITHUB_REPOSITORY", "different/repo"),
                             ("GITHUB_REF", "refs/tags/v1.1.1"),
                             ("GITHUB_EVENT_NAME", "release"),
                             ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_SHA", "main")):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                exact_event(dict(event, **{key: invalid}))

    def test_jdk_evidence_tracks_existing_and_new_stable_patches(self):
        with tempfile.TemporaryDirectory() as directory:
            toolcache = Path(directory).resolve()
            for version in ("25.0.5+1.2", "25.0.6+9", "25.0.6+1.2", "25.0.4.1.202+1", "25.0.4.1+1.2.3"):
                with self.subTest(version=version):
                    values = self.setup_java_fixture(toolcache, version)
                    home, observed = verified_java(values)
                    self.assertEqual((str(home), observed), (values["JAVA_HOME"], version))

    def test_jdk_evidence_rejects_mismatches(self):
        with tempfile.TemporaryDirectory() as directory:
            toolcache = Path(directory).resolve()
            baseline = self.setup_java_fixture(toolcache, "25.0.5+1.2")
            other = self.setup_java_fixture(toolcache, "25.0.6+9")
            for key, invalid, stage in (
                ("JAVA_LTS_MAJOR", "26", "java-lts-major-differs"),
                ("ERDMAID_SETUP_JAVA_VERSION", "26.0.6+9", "jdk-version-not-stable-25"),
                ("ERDMAID_SETUP_JAVA_VERSION", "25.0.6-ea+9", "jdk-version-not-stable-25"),
                ("ERDMAID_SETUP_JAVA_VERSION", "25", "jdk-version-not-stable-25"),
                ("ERDMAID_SETUP_JAVA_VERSION", "25.0.6+9", "jdk-provenance-differs"),
                ("ERDMAID_SETUP_JAVA_PATH", other["ERDMAID_SETUP_JAVA_PATH"], "jdk-provenance-differs"),
                ("JAVA_HOME", other["JAVA_HOME"], "jdk-provenance-differs"),
                ("PATH", other["PATH"], "jdk-provenance-differs"),
                ("RUNNER_TOOL_CACHE", str(toolcache / "wrong-cache"), "jdk-provenance-differs"),
            ):
                with self.subTest(key=key, invalid=invalid), self.assertRaisesRegex(RuntimeError, stage):
                    verified_java(dict(baseline, **{key: invalid}))
            altered = toolcache / "Java_Temurin_jdk" / "25.0.5-1.2" / "aarch64"
            altered.mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, "jdk-provenance-differs"):
                verified_java(dict(baseline, JAVA_HOME=str(altered), ERDMAID_SETUP_JAVA_PATH=str(altered)))

    @staticmethod
    def setup_java_fixture(toolcache, version):
        home = toolcache / "Java_Zulu_jdk" / version.replace("+", "-") / "x64"
        java = home / "bin" / "java"
        java.parent.mkdir(parents=True, exist_ok=True)
        java.write_text("#!/bin/sh\nexit 40\n", encoding="utf-8")
        java.chmod(0o700)
        return {"RUNNER_TOOL_CACHE": str(toolcache), "JAVA_LTS_MAJOR": "25", "JAVA_HOME": str(home),
                "ERDMAID_SETUP_JAVA_PATH": str(home), "ERDMAID_SETUP_JAVA_VERSION": version,
                "PATH": str(java.parent)}

    def test_overlay_only_governs_kotlin_compiler_pin(self):
        original = b"before\n" + OLD + b'    id("org.jetbrains.changelog") version "2.5.0"\n'
        self.assertEqual(overlay(original), original.replace(OLD, NEW, 1))
        for bad in (b"", OLD + OLD, OLD + NEW):
            with self.assertRaises(RuntimeError):
                overlay(bad)

    def test_extraction_verdict_rejects_incomplete_or_ambiguous_lists(self):
        expected = production_paths(["src/main/kotlin/Foo.kt", "sub/src/main/java/Foo.java",
                                     "src/test/kotlin/Test.kt", "build/Fake.kt"])
        self.assertEqual(expected, {"src/main/kotlin/Foo.kt", "sub/src/main/java/Foo.java"})
        paths = [[name] for name in sorted(expected)]
        self.assertEqual(verify_coverage(expected, [["path"]] + paths), 2)
        for rows in ([], [["path"]], [["other"]] + paths,
                     [["path"], paths[0]], [["path"]] + paths * 2,
                     [["path"]] + paths + [["src/test/kotlin/Test.kt"]]):
            with self.assertRaises(RuntimeError):
                verify_coverage(expected, rows)


    def test_sarif_generation_requests_required_native_evidence(self):
        cli = "/runner/codeql"
        db = Path("/runner/db")
        output = Path("/runner/results/result.sarif")
        invoke = Mock()
        run_query_suite(invoke, cli, db, output)
        self.assertEqual(invoke.call_args_list, [
            call("run-queries", cli, "database", "run-queries", "--threads=2", "--", str(db), SUITE),
            call("interpret-results", cli, "database", "interpret-results",
                 "--format=sarifv2.1.0", "--sarif-category=/language:java-kotlin",
                 "--sarif-group-rules-by-pack", "--sarif-include-diagnostics",
                 f"--output={output}", "--threads=2", "--", str(db), SUITE),
        ])
        invoke = Mock(side_effect=RuntimeError("query process failed"))
        with self.assertRaisesRegex(RuntimeError, "query process failed"):
            run_query_suite(invoke, cli, db, output)
        self.assertEqual(invoke.call_count, 1)

    def test_diagnostic_runner_ownership_is_exact(self):
        path = ".github/workflows/erdmaid-111-codeql-diagnostic.yml"
        root = Path(__file__).resolve().parents[1]
        registry = json.loads((root / ".github/dependency-update-policy.json").read_text())
        owners = [entry for entry in registry["entries"]
                  if path in entry["source_paths"] and entry.get("provenance", {}).get("label")]
        self.assertEqual(len(owners), 1)
        self.assertEqual(owners[0]["source"], path)
        self.assertEqual(owners[0]["source_paths"], [path])
        self.assertEqual(owners[0]["strategy"], "UPDATE_PR")
        provenance = owners[0]["provenance"]
        self.assertEqual(provenance, {"label": "ubuntu-26.04", "job": "diagnostic"})
        read_jobs = runpy.run_path(str(root / "scripts/check-workflow-policy.py"))["read_jobs"]
        jobs = read_jobs((root / path).read_text())
        self.assertIn(provenance["job"], jobs)
        selectors = re.findall(r"(?m)^    runs-on: (\S+)[ \t]*$", jobs[provenance["job"]])
        self.assertEqual(selectors, [provenance["label"]])

    def test_workflow_exposes_no_publication_or_raw_transport(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/erdmaid-111-codeql-diagnostic.yml").read_text()
        before_permissions, rest = workflow.split("\npermissions:\n", 1)
        self.assertTrue(before_permissions.endswith("\non:\n  workflow_dispatch:"))
        for forbidden in ("push:", "pull_request:", "schedule:", "release:", "workflow_call:"):
            self.assertNotIn(forbidden, before_permissions)
        self.assertIn("  contents: read\n", rest)
        for forbidden in ("secrets.", "contents: write", "actions: write", "security-events:",
                          "id-token:", "upload-artifact", "signPlugin", "publishPlugin"):
            self.assertNotIn(forbidden, workflow)
        for required in ("github.ref == 'refs/heads/main'", "github.run_attempt == 1",
                         "persist-credentials: false", "runs-on: ubuntu-26.04", "needs: java-lts", "check-latest: true",
                         "uses: $/.github/workflows/java-lts.yml", "id: jdk", "distribution: zulu",
                         "ERDMAID_SETUP_JAVA_VERSION: ${{ steps.jdk.outputs.version }}",
                         "ERDMAID_SETUP_JAVA_PATH: ${{ steps.jdk.outputs.path }}"):
            self.assertIn(required, workflow)


if __name__ == "__main__":
    unittest.main()
