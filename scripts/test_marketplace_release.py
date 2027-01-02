#!/usr/bin/env python3
"""Fail-closed static contract tests for the Marketplace release workflow."""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
BUILD = ROOT / "build.gradle.kts"
CODEQL = ROOT / ".github" / "workflows" / "codeql.yml"


class MarketplaceReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = WORKFLOW.read_text(encoding="utf-8")
        self.build = BUILD.read_text(encoding="utf-8")

    def test_codeql_cadence_weekly_manual_without_routine_pr(self):
        codeql = CODEQL.read_text(encoding="utf-8")
        triggers, remainder = codeql.split("\npermissions:", 1)
        self.assertIn("  workflow_dispatch:", triggers)
        self.assertIn("  schedule:", triggers)
        self.assertIn('    - cron: "47 3 * * 3"', triggers)
        for forbidden in ("pull_request", "pull_request_target", "push",
                          "merge_group", "workflow_run"):
            self.assertNotRegex(triggers, rf"(?m)^  {forbidden}:")
        self.assertNotIn("github.event.pull_request", remainder)
        self.assertIn("candidate_sha:", triggers)
        self.assertIn("Verify exact protected-main candidate", remainder)
        self.assertIn("Fail closed on invalid or High/Critical security evidence", remainder)
        self.assertIn("release_codeql_verdict.py", remainder)
        self.assertIn("retention-days: 90", remainder)
        self.assertIn("- language: actions", remainder)
        self.assertIn("- language: java-kotlin", remainder)
        self.assertIn("build-mode: autobuild", remainder)
        self.assertIn("name: CodeQL schedule guard", remainder)
        self.assertIn('if [ "$GITHUB_EVENT_NAME" != "schedule" ]; then', remainder)
        self.assertIn(".head_sha == $sha", remainder)
        analyze = remainder.split("\n  analyze:\n", 1)[1]
        self.assertEqual(re.findall(r"(?m)^    needs: (.+)$", analyze),
                         ["[ scan-guard, java-lts ]"])
        self.assertEqual(remainder.count("    uses: $/.github/workflows/java-lts.yml\n    permissions: {}\n"), 1)
        self.assertIn("java-version: ${{ needs.java-lts.outputs.major }}", analyze)
        self.assertIn("if: needs.scan-guard.outputs.should_scan == 'true'", remainder)

    def test_new_marketplace_publication_requires_codeql(self):
        prerequisite, publisher = self.workflow.split("\n  publish:\n", 1)
        publisher, _ = publisher.split("\n  release_gate:\n", 1)
        self.assertIn("  codeql_preflight:", prerequisite)
        self.assertIn("  qodana_preflight:", prerequisite)
        self.assertIn("uses: $/.github/workflows/qodana-scan.yml", prerequisite)
        self.assertIn("candidate_sha: ${{ needs.codeql_preflight.outputs.candidate_sha }}", prerequisite)
        self.assertIn('test "$tag_sha" = "$QODANA_SOURCE_SHA"', publisher)
        self.assertEqual(re.findall(r"(?m)^    needs: (.+)$", publisher),
                         ["[ codeql_preflight, qodana_preflight, java-lts ]"])
        self.assertEqual(prerequisite.count("    uses: $/.github/workflows/java-lts.yml\n    permissions: {}\n"), 1)
        self.assertIn("java-version: ${{ needs.java-lts.outputs.major }}", publisher)
        self.assertIn("Run trusted exact-source CodeQL reuse/dispatch/join/wait", prerequisite)
        self.assertIn("Classify previously completed Marketplace recovery", prerequisite)
        self.assertIn("steps.recovery.outputs.publish == 'true'", prerequisite)
        self.assertIn("ref: main", prerequisite)
        self.assertIn("path: .trusted-codeql-preflight", prerequisite)
        self.assertIn(".trusted-codeql-preflight/scripts/release_codeql_gate.py", prerequisite)
        self.assertIn("actions: write", prerequisite)
        self.assertNotIn("contents: write", prerequisite)
        self.assertNotIn("environment: jetbrains-marketplace", prerequisite)
        self.assertNotIn("id-token: write", prerequisite)
        self.assertNotIn("attestations: write", prerequisite)
        for forbidden in ("signPlugin", "publishPlugin", "gh release upload"):
            self.assertNotIn(forbidden, prerequisite)
        self.assertNotIn("actions: write", publisher)
        self.assertIn("actions: read", publisher)
        self.assertIn("contents: write", publisher)
        self.assertIn("environment: jetbrains-marketplace", publisher)
        for required in ("Resolve publication recovery state", "Sign exact Marketplace artifact",
                         "Lock publication identity", "Publish verified artifact to JetBrains Marketplace"):
            self.assertIn(required, publisher)
        self.assertNotIn("scripts/release_codeql_gate.py", publisher)

    def job(self, name):
        marker = f"\n  {name}:\n"
        return re.split(r"\n  [A-Za-z0-9_-]+:\n", self.workflow.split(marker, 1)[1], maxsplit=1)[0]

    def step_shell(self, job, name):
        step = self.job(job).split(f"\n      - name: {name}\n", 1)[1]
        step = step.split("\n      - name: ", 1)[0]
        return textwrap.dedent(step.split("\n        run: |\n", 1)[1])

    def run_fixture(self, shell, **env):
        return subprocess.run(["bash", "-c", shell], env={"PATH": os.defpath, **env},
                              text=True, capture_output=True, check=False)

    def test_optional_proof_state_machine(self):
        shell = self.step_shell("codeql_preflight", "Require expected optional CodeQL proof state")
        states = ("success", "failure", "skipped", "cancelled", "", "unexpected")
        for requested, result in itertools.product(("true", "false", ""), states):
            with self.subTest(requested=requested, result=result):
                fixture = self.run_fixture(shell, LOCAL_PROOF_REQUESTED=requested, LOCAL_PROOF_RESULT=result)
                self.assertEqual(fixture.returncode == 0,
                                 (requested, result) in {("true", "success"), ("false", "skipped")})

    def evaluate_release_condition(self, condition, results, cancelled):
        """Evaluate only the restricted conjunction used by this workflow.

        This independently interprets the actual expression, not the expected
        dependency list. It is not a GitHub runner emulator; syntax is checked
        separately by actionlint.
        """
        expression = re.fullmatch(r"\$\{\{ (.+) \}\}", condition)
        self.assertIsNotNone(expression)
        def evaluate(term):
            if term == "!cancelled()":
                return not cancelled
            match = re.fullmatch(r"needs[.]([A-Za-z0-9_-]+)[.]result == 'success'", term)
            self.assertIsNotNone(match, f"unsupported release condition term: {term}")
            return results.get(match[1]) == "success"
        return all([evaluate(term) for term in expression[1].split(" && ")])

    def test_mandatory_dependency_status_truth_table(self):
        for job, mandatory in (
            ("qodana_preflight", ("codeql_preflight", "java-lts")),
            ("publish", ("codeql_preflight", "qodana_preflight", "java-lts")),
        ):
            condition, = re.findall(r"(?m)^    if: (.+)$", self.job(job))
            names = (*mandatory, "codeql_v111_local_proof")
            statuses = ("success", "failure", "cancelled", "skipped", "unexpected", "")
            # Deliberately include the optional transitive ancestor among test
            # inputs: its skipped state must not decide either downstream gate.
            # The oracle is independently fixed by the mandatory contract.
            for cancelled, *values in itertools.product((False, True), *([statuses] * len(names))):
                with self.subTest(job=job, cancelled=cancelled, values=values):
                    self.assertEqual(len(names), len(values))
                    results = {name: values[index] for index, name in enumerate(names)}
                    observed = self.evaluate_release_condition(condition, results, cancelled)
                    expected = not cancelled and all(results[key] == "success" for key in mandatory)
                    self.assertEqual(observed, expected)

    def test_condition_evaluator_checks_actual_terms(self):
        # Harmless fictional dependencies validate the restricted evaluator
        # independently of the production workflow's fixed mandatory list.
        sample = "${{ !cancelled() && needs.a.result == 'success' && needs.b.result == 'success' }}"
        self.assertTrue(self.evaluate_release_condition(sample, {"a": "success", "b": "success"}, False))
        self.assertFalse(self.evaluate_release_condition(sample, {"a": "success", "b": "skipped"}, False))
        self.assertFalse(self.evaluate_release_condition(sample, {"a": "success", "b": "success"}, True))
        self.assertFalse(self.evaluate_release_condition(sample, {"a": "success"}, False))
        with self.assertRaises(AssertionError):
            self.evaluate_release_condition("${{ unknown() }}", {}, False)

    def test_publisher_reports_only_verified_terminal_disposition(self):
        shell = self.step_shell("publish", "Record verified publication disposition")
        cases = {("true", "success"): "published", ("false", "skipped"): "verified-existing"}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            for required, outcome in itertools.product(("true", "false", ""), ("success", "skipped", "failure", "cancelled", "")):
                with self.subTest(required=required, outcome=outcome):
                    output.unlink(missing_ok=True)
                    fixture = self.run_fixture(shell, PUBLISH_REQUIRED=required, COMPLETE_OUTCOME=outcome,
                                               GITHUB_OUTPUT=str(output))
                    expected = cases.get((required, outcome))
                    self.assertEqual(fixture.returncode == 0, expected is not None)
                    if expected:
                        self.assertEqual(output.read_text(), f"disposition={expected}\n")
                    else:
                        self.assertFalse(output.exists())

    def test_terminal_release_gate_rejects_unverified_job_or_publication(self):
        gate = self.job("release_gate")
        self.assertIn("    if: ${{ !cancelled() }}", gate)
        self.assertIn("    permissions: {}", gate)
        self.assertNotIn("secrets.", gate)
        shell = self.step_shell("release_gate", "Require successful release prerequisites and verified publication")
        base = dict(LOCAL_PROOF_REQUESTED="false", LOCAL_PROOF_RESULT="skipped",
                    CODEQL_RESULT="success", QODANA_RESULT="success", JAVA_LTS_RESULT="success",
                    PUBLISH_RESULT="success", DISPOSITION="published")
        for mode in ("published", "verified-existing"):
            self.assertEqual(self.run_fixture(shell, **{**base, "DISPOSITION": mode}).returncode, 0)
        self.assertEqual(self.run_fixture(shell, **{**base, "LOCAL_PROOF_REQUESTED": "true",
                                                   "LOCAL_PROOF_RESULT": "success"}).returncode, 0)
        for key in ("CODEQL_RESULT", "QODANA_RESULT", "JAVA_LTS_RESULT", "PUBLISH_RESULT"):
            for result in ("failure", "cancelled", "skipped", "", "unexpected"):
                with self.subTest(key=key, result=result):
                    self.assertNotEqual(self.run_fixture(shell, **{**base, key: result}).returncode, 0)
        for requested, result in itertools.product(("true", "false", ""), ("success", "failure", "skipped", "cancelled", "", "unexpected")):
            with self.subTest(requested=requested, result=result):
                fixture = self.run_fixture(shell, **{**base, "LOCAL_PROOF_REQUESTED": requested, "LOCAL_PROOF_RESULT": result})
                self.assertEqual(fixture.returncode == 0,
                                 (requested, result) in {("true", "success"), ("false", "skipped")})
        for disposition in ("", "pending", "skipped", "unexpected"):
            self.assertNotEqual(self.run_fixture(shell, **{**base, "DISPOSITION": disposition}).returncode, 0)

    def test_exact_source_codeql_provenance_and_retention(self):
        codeql = CODEQL.read_text(encoding="utf-8")
        self.assertIn("run-name: CodeQL source ${{ inputs.candidate_sha || github.sha }}", codeql)
        self.assertIn("group: codeql-${{ inputs.candidate_sha || github.sha }}", codeql)
        self.assertIn("cancel-in-progress: false", codeql)
        for step in ("Verify exact checkout", "Verify protected-main ancestry",
                     "Record analyzed source", "Verify protected-main ancestry after analysis"):
            self.assertIn(step, codeql)
        self.assertIn("codeql-source-${{ env.EXPECTED_SHA }}-${{ matrix.language }}", codeql)
        self.assertIn("codeql-${{ env.EXPECTED_SHA }}-${{ matrix.language }}", codeql)
        self.assertIn("source-identity.json", codeql)
        self.assertIn("git merge-base --is-ancestor", codeql)
        self.assertIn("if [ \"$GITHUB_EVENT_NAME\" = \"schedule\" ]; then", codeql)

    def test_release_and_explicit_recovery_trigger_keep_environment_boundary(self):
        self.assertIn("release:\n    types: [released]", self.workflow)
        self.assertIn("workflow_dispatch:", self.workflow)
        self.assertIn("release_tag:", self.workflow)
        self.assertNotIn("pull_request:", self.workflow)
        self.assertNotIn("pull_request_target:", self.workflow)
        self.assertIn(
            "github.event_name == 'release' && github.event.release.tag_name || inputs.release_tag",
            self.workflow,
        )
        self.assertIn("environment: jetbrains-marketplace", self.workflow)
        self.assertIn("persist-credentials: false", self.workflow)

    def test_release_tag_and_reviewed_main_are_fail_closed(self):
        self.assertIn("Stable release tags must be vMAJOR.MINOR.PATCH", self.workflow)
        self.assertIn('git merge-base --is-ancestor "$tag_sha" origin/main', self.workflow)
        self.assertIn("marketplace_candidate.py validate-version", self.workflow)

    def test_author_signing_verification_attestation_and_publication_order(self):
        required = [
            "Sign exact Marketplace artifact",
            "Verify signed Marketplace artifact",
            "Capture verified signed artifact",
            "Attest verified signed artifact",
            "Lock publication identity",
            "Publish verified artifact to JetBrains Marketplace",
            "Recheck signed artifact identity",
            "Upload verified signed GitHub Release asset",
            "Mark publication complete",
        ]
        positions = [self.workflow.index(value) for value in required]
        self.assertEqual(sorted(positions), positions)
        self.assertIn("publishPlugin -x signPlugin", self.workflow)
        self.assertRegex(self.workflow, r"uses: actions/attest@[0-9a-f]{40}")
        self.assertIn("id-token: write", self.workflow)
        self.assertIn("attestations: write", self.workflow)

    def test_release_credentials_are_explicit_and_candidate_workflow_remains_separate(self):
        for secret in (
            "PUBLISH_TOKEN",
            "CERTIFICATE_CHAIN",
            "PRIVATE_KEY",
            "PRIVATE_KEY_PASSWORD",
        ):
            self.assertIn(f"secrets.{secret}", self.workflow)
        self.assertIn('providers.environmentVariable("PUBLISH_TOKEN")', self.build)
        self.assertIn('providers.environmentVariable("CERTIFICATE_CHAIN")', self.build)
        self.assertIn('providers.environmentVariable("PRIVATE_KEY")', self.build)
        self.assertIn('providers.environmentVariable("PRIVATE_KEY_PASSWORD")', self.build)

    def test_recovery_is_fail_closed(self):
        self.assertIn("Pending Marketplace publication identity exists", self.workflow)
        self.assertIn("Published identity requires its original pending identity", self.workflow)
        self.assertIn("Pending and published release identities conflict", self.workflow)
        self.assertIn('[ "$pending_canonical" = "$published_canonical" ]', self.workflow)
        self.assertIn('.marketplace_channel == "default"', self.workflow)
        self.assertIn(".author_signed == true", self.workflow)
        self.assertIn("Published signed asset digest does not match release identity", self.workflow)
        self.assertIn("Signed GitHub Release asset exists without a completed publication identity", self.workflow)
        self.assertIn('publication_state: "pending"', self.workflow)


if __name__ == "__main__":
    unittest.main()
