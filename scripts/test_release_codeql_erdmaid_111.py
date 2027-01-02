"""Offline-only guard tests. Run with python3 scripts/test_release_codeql_erdmaid_111.py."""
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
import warnings
import zipfile
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import release_codeql_erdmaid_111 as alternative
import release_codeql_gate as gate
import release_codeql_diagnostic_suite as suite_runner


class ScopedDiagnosticTest(unittest.TestCase):
    def setUp(self):
        self.repo = alternative.REPOSITORY
        self.sha = alternative.SOURCE
        self.tag = alternative.TAG
        self.now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        self.record = {
            "schema": 1, "issue": 201, "comment": 203, "hosted_run": 301,
            "expires_at": "2026-12-27T00:00:00Z",
        }
        self.owner = {"id": alternative.OWNER_ID, "type": "User"}
        self.new_comment = {
            "issue_url": f"https://api.github.com/repos/{self.repo}/issues/201",
            "id": 203, "user": self.owner.copy(), "author_association": "OWNER",
            "created_at": "2026-12-21T19:00:00Z", "updated_at": "2026-12-21T19:00:00Z",
            "body": alternative.approval_text(self.record),
        }

    def check_approval(self):
        def gh(endpoint):
            if endpoint == f"repos/{self.repo}":
                return {"owner": self.owner, "full_name": self.repo}
            if endpoint == f"repos/{self.repo}/issues/comments/203":
                return self.new_comment
            raise AssertionError(endpoint)
        alternative.verify_approval(self.record, self.repo, gh, self.now)

    def test_diagnostic_suite_rejects_empty_and_failed_results(self):
        with self.assertRaisesRegex(ValueError, "suite is empty"):
            suite_runner.run_suite(unittest.TestSuite())

        def fail():
            self.fail("synthetic diagnostic fixture failure")

        def error():
            raise RuntimeError("synthetic diagnostic fixture error")

        for case in (fail, error):
            with self.subTest(case=case.__name__), contextlib.redirect_stderr(io.StringIO()):
                suite = unittest.TestSuite([unittest.FunctionTestCase(case)])
                with self.assertRaisesRegex(ValueError, "negative controls failed"):
                    suite_runner.run_suite(suite)

    def test_diagnostic_suite_runs_without_private_proof_environment(self):
        key = alternative.PRIVATE_PROOF_ENV
        marker = "synthetic-private-proof-marker"

        def check_environment():
            self.assertNotIn(key, os.environ)

        suite = unittest.TestSuite([unittest.FunctionTestCase(check_environment)])
        with patch.dict(os.environ, {key: marker}), contextlib.redirect_stderr(io.StringIO()):
            suite_runner.run_suite(suite)
            self.assertEqual(os.environ[key], marker)

    def test_diagnostic_suite_rejects_cached_foreign_module_before_loading(self):
        for name in (suite_runner.GATE_MODULE, suite_runner.FIXTURE_MODULE):
            foreign = ModuleType(name)
            foreign.__file__ = "/untrusted/foreign-diagnostic.py"
            with self.subTest(module=name), patch.dict(sys.modules, {name: foreign}), \
                 patch.object(unittest.TestLoader, "loadTestsFromName") as load:
                with self.assertRaisesRegex(ValueError, "Unexpected diagnostic module origin"):
                    suite_runner.self_test()
                load.assert_not_called()

    def test_gate_self_test_rejects_foreign_runner_before_execution(self):
        foreign = ModuleType("release_codeql_diagnostic_suite")
        foreign.__file__ = "/untrusted/foreign-runner.py"

        def unexpected():
            self.fail("foreign diagnostic runner must not execute")

        foreign.__dict__["self_test"] = unexpected
        with (
            patch.dict(sys.modules, {foreign.__name__: foreign}),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "Unexpected diagnostic test runner origin"),
        ):
            gate.self_test()

    def test_diagnostic_suite_rejects_loader_error(self):
        def failed_load(loader, _name):
            loader.errors.append("synthetic fixture load failure")
            return unittest.TestSuite()

        with (
            patch.object(unittest.TestLoader, "loadTestsFromName", autospec=True, side_effect=failed_load),
            self.assertRaisesRegex(ValueError, "suite could not be loaded"),
        ):
            suite_runner.self_test()

    def test_exact_owner_and_bound_statement(self):
        self.check_approval()

    def test_check_approval_window_helper_and_cli(self):
        alternative.check_approval_window(self.record, self.now)
        for bad in (
            dict(self.record, expires_at="2026-12-22T00:00:00Z"),
            dict(self.record, expires_at="2026-12-29T00:00:01Z"),
            dict(self.record, expires_at="not-a-timestamp"),
            {k: v for k, v in self.record.items() if k != "expires_at"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                alternative.check_approval_window(bad, self.now)
        with tempfile.TemporaryDirectory() as temp:
            rec_path = Path(temp) / "approval.json"
            rec_path.write_text(json.dumps(self.record), encoding="utf-8")
            self.assertEqual(alternative.main(["check-approval", str(rec_path)], now=self.now), 0)
            # A valid approval at lock time may expire before the publish step.
            expiry = alternative.timestamp(self.record["expires_at"])
            self.assertEqual(alternative.main(["check-approval", str(rec_path)], now=expiry - timedelta(seconds=1)), 0)
            with self.assertRaisesRegex(ValueError, "approval expired"):
                alternative.main(["check-approval", str(rec_path)], now=expiry)
            rec_path.write_text(json.dumps(dict(self.record, expires_at="2026-12-20T00:00:00Z")), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "approval expired"):
                alternative.main(["check-approval", str(rec_path)], now=self.now)

    def test_publication_launch_window_helper_and_cli(self):
        expiry = alternative.timestamp(self.record["expires_at"])
        cutoff = expiry - timedelta(minutes=alternative.PUBLICATION_JOB_TIMEOUT_MINUTES)
        with tempfile.TemporaryDirectory() as temp:
            rec_path = Path(temp) / "approval.json"
            rec_path.write_text(json.dumps(self.record), encoding="utf-8")
            command = ["check-publication-window", str(rec_path)]
            # The same boundary applies before locking and immediately before publication.
            for now, accepted in ((cutoff - timedelta(seconds=1), True), (cutoff, False),
                                  (cutoff + timedelta(seconds=1), False),
                                  (expiry - timedelta(seconds=1), False)):
                with self.subTest(now=now):
                    # Ordinary proof validation retains the existing deadline semantics.
                    self.assertEqual(alternative.main(["check-approval", str(rec_path)], now=now), 0)
                    if accepted:
                        self.assertEqual(alternative.check_publication_window(self.record, now), expiry)
                        self.assertEqual(alternative.main(command, now=now), 0)
                    else:
                        with self.assertRaisesRegex(ValueError, "insufficient approval window"):
                            alternative.check_publication_window(self.record, now)
                        with self.assertRaisesRegex(ValueError, "insufficient approval window"):
                            alternative.main(command, now=now)
            with self.assertRaisesRegex(ValueError, "approval expired"):
                alternative.main(command, now=expiry)
            for invalid in (dict(self.record, expires_at="2026-12-29T00:00:01Z"),
                            dict(self.record, expires_at="not-a-timestamp"),
                            {k: v for k, v in self.record.items() if k != "expires_at"}):
                rec_path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    alternative.main(command, now=self.now)

    def test_publication_check_reloads_owner_and_comment_both_times(self):
        repository_api = f"repos/{self.repo}"
        comment_api = f"repos/{self.repo}/issues/comments/{self.record['comment']}"

        def gh(command, **kwargs):
            self.assertEqual(command[:6], ["gh", "api", "--method", "GET",
                                          "--hostname", "github.com"])
            self.assertEqual(kwargs, {"text": True, "stderr": subprocess.PIPE, "timeout": 30})
            if command[6] == repository_api:
                return json.dumps({"owner": self.owner, "full_name": self.repo})
            self.assertEqual(command[6], comment_api)
            return json.dumps(self.new_comment)

        with tempfile.TemporaryDirectory() as temp, \
             patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}), \
             patch.object(subprocess, "check_output", side_effect=gh) as request:
            rec_path = Path(temp) / "approval.json"
            rec_path.write_text(json.dumps(self.record), encoding="utf-8")
            command = ["check-publication-approval", str(rec_path)]
            self.assertEqual(alternative.main(command, now=self.now), 0)
            self.assertEqual([c.args[0][-1] for c in request.call_args_list],
                             [repository_api, comment_api])
            # A previously valid pre-lock approval was edited before publication.
            self.new_comment["updated_at"] = "2026-12-21T19:01:00Z"
            with self.assertRaisesRegex(ValueError, "edited, future or out-of-window"):
                alternative.main(command, now=self.now)
            self.assertEqual([c.args[0][-1] for c in request.call_args_list],
                             [repository_api, comment_api] * 2)

    def test_publication_check_rejects_deleted_or_unavailable_comment(self):
        repository = json.dumps({"owner": self.owner, "full_name": self.repo})
        # Simulate API failures without using the network or logging diagnostic bodies.
        failures = (
            subprocess.CalledProcessError(1, ["gh"], stderr="synthetic deleted 404"),
            subprocess.TimeoutExpired(["gh"], 30, stderr="synthetic timeout"),
            OSError("synthetic gh unavailable"),
            "synthetic invalid JSON",
            "null",
            "{}",
        )
        with tempfile.TemporaryDirectory() as temp, \
             patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}):
            rec_path = Path(temp) / "approval.json"
            rec_path.write_text(json.dumps(self.record), encoding="utf-8")
            command = ["check-publication-approval", str(rec_path)]
            for unavailable in failures:
                with self.subTest(unavailable=str(unavailable)), \
                     patch.object(subprocess, "check_output",
                                  side_effect=[repository, unavailable]) as request, \
                     self.assertRaises(ValueError) as error:
                    alternative.main(command, now=self.now)
                self.assertEqual(request.call_count, 2)
                self.assertNotIn("synthetic", str(error.exception))

    def test_publication_check_rejects_wrong_scope_or_expiry_before_api(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(subprocess, "check_output") as request:
            rec_path = Path(temp) / "approval.json"
            rec_path.write_text(json.dumps(self.record), encoding="utf-8")
            command = ["check-publication-approval", str(rec_path)]
            with patch.dict(os.environ, {"GITHUB_REPOSITORY": "luceat-lux-vestra/zMyBatis"}):
                with self.assertRaisesRegex(ValueError, "publication repository mismatch"):
                    alternative.main(command, now=self.now)
            cutoff = (alternative.timestamp(self.record["expires_at"])
                      - timedelta(minutes=alternative.PUBLICATION_JOB_TIMEOUT_MINUTES))
            with patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}):
                with self.assertRaisesRegex(ValueError, "insufficient approval window"):
                    alternative.main(command, now=cutoff)
            request.assert_not_called()

    def test_publication_check_revalidates_window_after_api(self):
        cutoff = (alternative.timestamp(self.record["expires_at"])
                  - timedelta(minutes=alternative.PUBLICATION_JOB_TIMEOUT_MINUTES))
        responses = {
            f"repos/{self.repo}": {"owner": self.owner, "full_name": self.repo},
            f"repos/{self.repo}/issues/comments/{self.record['comment']}": self.new_comment,
        }
        endpoints = []

        def gh(endpoint):
            endpoints.append(endpoint)
            return responses[endpoint]

        def read_clock(values):
            try:
                return next(values)
            except StopIteration as exc:
                raise AssertionError("unexpected extra approval clock read") from exc

        for after in (cutoff, cutoff + timedelta(seconds=1)):
            with self.subTest(after=after):
                clock_values = iter((cutoff - timedelta(seconds=1), after))
                with self.assertRaisesRegex(ValueError, "insufficient approval window"):
                    alternative.check_publication_approval(self.record, gh, partial(read_clock, clock_values))
                self.assertFalse(list(clock_values), "both approval clock readings must be consumed")
        self.assertEqual(endpoints, list(responses) * 2)

    def test_wrong_edited_expired_or_ambiguous_owner_approval(self):
        cases = [
            ("owner account", "owner", {"id": 5}),
            ("approval author", "comment", {"user": {"id": 5, "type": "User"}}),
            ("owner association", "comment", {"author_association": "MEMBER"}),
            ("edited owner comment", "comment", {"updated_at": "2026-12-21T19:01:00Z"}),
            ("wrong issue", "comment", {"issue_url": f"https://api.github.com/repos/{self.repo}/issues/37"}),
            ("wrong exact proof", "comment", {"body": self.new_comment["body"].replace("2.4.21", "2.5.0")}),
            ("future approval", "comment", {"created_at": "2026-12-25T19:00:00Z",
                                           "updated_at": "2026-12-25T19:00:00Z"}),
            ("expired approval", "record", {"expires_at": "2026-12-22T00:00:00Z"}),
            ("too long", "record", {"expires_at": "2026-12-29T00:00:00Z"}),
            ("other hosted run", "record", {"hosted_run": 100}),
            ("boolean identifier", "record", {"hosted_run": True}),
            ("unexpected input", "record", {"approve": True}),
        ]
        for label, place, value in cases:
            with self.subTest(case=label):
                obj = {"owner": self.owner, "comment": self.new_comment, "record": self.record}[place]
                before = obj.copy()
                try:
                    obj.update(value)
                    with self.assertRaises(ValueError):
                        self.check_approval()
                finally:
                    obj.clear()
                    obj.update(before)

    def test_default_strict_and_no_lateral_scope(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(alternative, "ROOT", Path(temp)):
            self.assertIsNone(alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3))
            (Path(temp) / "approval.json").write_text("malformed")
            for variant in (("9" * 40, self.tag, self.repo), (self.sha, "v1.1.2", self.repo),
                            (self.sha, self.tag, "luceat-lux-vestra/zMyBatis")):
                with self.subTest(variant=variant):
                    self.assertIsNone(alternative.maybe_verify(gate, *variant, 3))
            with self.assertRaises(ValueError):
                alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3)

    def transport_fixture(self, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)  # intentional duplicate fixture
            for name, body, mode in entries:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = mode << 16
                archive.writestr(info, body, compress_type=zipfile.ZIP_DEFLATED)
        raw = buf.getvalue()
        encoded = base64.b64encode(raw).decode("ascii")
        settings = {"PRIVATE_PROOF_ARCHIVE_SHA": hashlib.sha256(raw).hexdigest(),
                    "PRIVATE_PROOF_ARCHIVE_SIZE": len(raw),
                    "PRIVATE_PROOF_BASE64_SIZE": len(encoded)}
        return encoded, settings

    def test_transport_verified_private_files_removed_after_validation(self):
        data = {"exact/create.log": b"exact original", "local/proof.sarif": b"local original"}
        hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()}
        proof, settings = self.transport_fixture([(n, v, stat.S_IFREG | 0o600) for n, v in data.items()])
        paths = []

        def observe(root, git):
            paths.append(root)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            for name, raw in data.items():
                file = root / name
                self.assertEqual(file.read_bytes(), raw)
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            return {"verified": True}

        with patch.multiple(alternative, PROOF=hashes, **settings), \
             patch.object(alternative, "verify_local", side_effect=observe):
            self.assertEqual(alternative.verify_private_bundle(proof, None), {"verified": True})
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].exists())

    def test_transport_rejects_bad_envelope_before_unpacking(self):
        proof, settings = self.transport_fixture([("local/proof.sarif", b"ok", stat.S_IFREG | 0o600)])
        changed = proof[:10] + ("A" if proof[10] != "A" else "B") + proof[11:]
        controls = [None, "", proof + "A", proof[:-1] + "!", "β" + proof[1:], changed]
        with patch.multiple(alternative, **settings), patch.object(alternative.zipfile, "ZipFile") as decode:
            for index, value in enumerate(controls):
                with self.subTest(case=index), self.assertRaises(ValueError) as error:
                    alternative.verify_private_bundle(value, None)
                self.assertNotIn(proof, str(error.exception))
            decode.assert_not_called()

    def test_transport_rejects_wrong_entries_even_if_outer_identity_matches(self):
        name = "local/proof.sarif"
        good = (name, b"ok", stat.S_IFREG | 0o600)
        controls = [
            ("missing", []),
            ("extra", [good, ("extra", b"v", stat.S_IFREG | 0o600)]),
            ("duplicate", [good, good]),
            ("unsafe unknown name", [("../proof.sarif", b"ok", stat.S_IFREG | 0o600)]),
            ("wrong original bytes", [(name, b"changed", stat.S_IFREG | 0o600)]),
            ("nonregular file", [(name, b"ok", stat.S_IFLNK | 0o600)]),
            ("oversized", [(name, b"x" * (alternative.PROOF_ENTRY_LIMIT + 1), stat.S_IFREG | 0o600)]),
        ]
        for label, entries in controls:
            with self.subTest(case=label):
                proof, settings = self.transport_fixture(entries)
                with patch.multiple(alternative, PROOF={name: hashlib.sha256(b"ok").hexdigest()}, **settings), \
                     patch.object(alternative, "verify_local") as verify:
                    with self.assertRaises(ValueError):
                        alternative.verify_private_bundle(proof, None)
                    verify.assert_not_called()

    def test_transport_does_not_activate_without_approval_or_replace_hosted_evidence(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(alternative, "ROOT", Path(temp)), \
             patch.object(alternative, "verify_private_bundle", return_value={"results": 0}) as local, \
             patch.object(alternative, "verify_hosted", side_effect=ValueError("exact hosted proof missing")) as hosted:
            self.assertIsNone(alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3,
                                                       private_proof="opaque"))
            local.assert_not_called()
            (Path(temp) / "approval.json").write_text(json.dumps(self.record))
            with patch.object(alternative, "verify_approval", side_effect=ValueError("rejected")):
                with self.assertRaisesRegex(ValueError, "rejected"):
                    alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3, private_proof="opaque")
            local.assert_not_called()
            hosted.assert_not_called()
            with patch.object(alternative, "verify_approval"):
                with self.assertRaisesRegex(ValueError, "exact hosted proof missing"):
                    alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3, private_proof="opaque")
            local.assert_called_once_with("opaque", gate.git)
            hosted.assert_called_once()
            hosted.side_effect = None
            hosted.return_value = {"exact_kotlin_status": "failure", "actions": {"results": 0}}
            with patch.object(alternative, "verify_approval") as approval:
                report = alternative.maybe_verify(gate, self.sha, self.tag, self.repo, 3,
                                                  private_proof="opaque")
            self.assertEqual(approval.call_count, 2)
            self.assertEqual(report["mode"], "owner-approved-local-diagnostic")
            self.assertEqual(report["hosted"]["exact_kotlin_status"], "failure")

    def test_cli_consumes_environment_before_preflight_and_never_renders_value(self):
        raw = "fixture-not-a-real-secret"

        def observe(sha, tag, repo, *, use_v111_local_codeql, private_proof):
            self.assertTrue(use_v111_local_codeql)
            self.assertEqual((sha, tag, repo), (self.sha, self.tag, self.repo))
            self.assertEqual(private_proof, raw)
            self.assertNotIn(alternative.PRIVATE_PROOF_ENV, os.environ)
            return {"mode": "owner-approved-local-diagnostic", "result": "fixture only"}

        output = io.StringIO()
        with patch.dict(os.environ, {alternative.PRIVATE_PROOF_ENV: raw, "GITHUB_REPOSITORY": self.repo,
                                    "GITHUB_STEP_SUMMARY": ""}), \
             patch.object(sys, "argv", ["gate", "--sha", self.sha, "--tag", self.tag,
                                        "--use-v111-local-codeql"]), \
             patch.object(gate, "run_preflight", side_effect=observe), contextlib.redirect_stdout(output):
            gate.main()
        self.assertIn("Exact Kotlin 2.5.0 CodeQL remains failed", output.getvalue())
        self.assertNotIn(raw, output.getvalue())

    def test_release_entry_requires_explicit_choice_and_does_not_dispatch(self):
        proof = {"mode": "owner-approved-local-diagnostic", "hosted": {"exact_kotlin_status": "failure"}}
        with patch.object(gate, "verify_source") as source, \
             patch.object(gate, "gh_json", return_value={"id": 3, "state": "active"}), \
             patch.object(gate, "maybe_verify", return_value=proof) as diagnostic, \
             patch.object(gate, "dispatch") as dispatch, \
             patch.object(gate, "select_run", side_effect=ValueError("strict path sentinel")) as ordinary:
            with self.assertRaisesRegex(ValueError, "strict path sentinel"):
                gate.run_preflight(self.sha, self.tag, self.repo)
            ordinary.assert_called_once()
            diagnostic.assert_not_called()
            with self.assertRaisesRegex(ValueError, "normal CodeQL gate"):
                gate.run_preflight(self.sha, self.tag, self.repo, private_proof="fixture")
            self.assertEqual(ordinary.call_count, 1)
            diagnostic.assert_not_called()

            source.reset_mock()
            self.assertEqual(gate.run_preflight(
                self.sha, self.tag, self.repo, use_v111_local_codeql=True,
                private_proof="fixture"), proof)
            self.assertEqual(source.call_count, 2)
            diagnostic.assert_called_once_with(gate, self.sha, self.tag, self.repo, 3,
                                               private_proof="fixture")

            diagnostic.return_value = None
            with self.assertRaisesRegex(ValueError, "no applicable protected-main approval"):
                gate.run_preflight(self.sha, self.tag, self.repo, use_v111_local_codeql=True)
            diagnostic.side_effect = ValueError("missing or malformed proof")
            with self.assertRaisesRegex(ValueError, "missing or malformed proof"):
                gate.run_preflight(self.sha, self.tag, self.repo, use_v111_local_codeql=True)
            self.assertEqual(ordinary.call_count, 1)
            dispatch.assert_not_called()

    def test_workflow_scopes_secret_and_gates_the_requested_candidate(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
        workflow = path.read_text()
        prefix, jobs = workflow.split("\njobs:\n", 1)
        _, downstream = jobs.split("\n  codeql_v111_local_proof:\n", 1)
        scoped, rest = downstream.split("\n  codeql_preflight:\n", 1)
        normal, remaining = rest.split("\n  qodana_preflight:\n", 1)
        self.assertIn("      use_v111_local_codeql:", prefix)
        self.assertIn("        default: false", prefix)
        for check in ("github.event_name == 'workflow_dispatch'", "inputs.use_v111_local_codeql",
                      "inputs.release_tag == 'v1.1.1'", "github.ref == 'refs/heads/main'",
                      "github.repository == 'luceat-lux-vestra/erdMaid'", "github.run_attempt == 1",
                      "environment: erdmaid-111-codeql-evidence", "ref: ${{ github.sha }}"):
            self.assertIn(check, scoped)
        self.assertNotIn("ref: main", scoped)
        self.assertEqual(workflow.count(alternative.PRIVATE_PROOF_ENV), 2)
        self.assertNotIn("actions: write", scoped)
        self.assertNotIn("contents: write", scoped)
        before, exact_step = scoped.split("\n      - name: Verify exact v1.1.1 private local CodeQL evidence\n", 1)
        self.assertNotIn(alternative.PRIVATE_PROOF_ENV, before)
        self.assertIn(alternative.PRIVATE_PROOF_ENV, exact_step)
        self.assertIn("--use-v111-local-codeql", exact_step)
        self.assertNotIn("git ", exact_step)
        self.assertNotIn(alternative.PRIVATE_PROOF_ENV, normal + remaining)
        self.assertIn("needs: codeql_v111_local_proof", normal)
        self.assertIn("&& !(github.event_name == 'workflow_dispatch' && inputs.use_v111_local_codeql)", normal)

        shell = normal.split("      - name: Require the requested protected v1.1.1 proof result\n", 1)[1]
        shell = shell.split("        run: |\n", 1)[1].split("\n      - name:", 1)[0]
        shell = textwrap.dedent(shell)
        valid = {"CHECKOUT_SHA": self.sha, "PROOF_JOB_RESULT": "success",
                 "PROOF_SOURCE_SHA": self.sha, "RELEASE_TAG": self.tag,
                 "RUN_ATTEMPT": "1", "WORKFLOW_REF": "refs/heads/main"}
        for change, expected in (({}, 0), ({"CHECKOUT_SHA": "a" * 40}, 1),
                                 ({"PROOF_SOURCE_SHA": ""}, 1),
                                 ({"PROOF_JOB_RESULT": "skipped"}, 1),
                                 ({"PROOF_JOB_RESULT": "failure"}, 1),
                                 ({"RUN_ATTEMPT": "2"}, 1),
                                 ({"WORKFLOW_REF": "refs/tags/v1.1.1"}, 1),
                                 ({"RELEASE_TAG": "v1.1.2"}, 1)):
            with self.subTest(change=change):
                result = subprocess.run(["bash", "-c", shell], env={**valid, **change},
                                        text=True, capture_output=True, check=False)
                self.assertEqual(result.returncode, expected, result.stderr)

        _, publish_job = remaining.split("\n  publish:\n", 1)
        for token in ("USE_V111_LOCAL_CODEQL: ${{ github.event_name == 'workflow_dispatch' && inputs.use_v111_local_codeql }}",
                      "RUN_ATTEMPT: ${{ github.run_attempt }}",
                      "WORKFLOW_REF: ${{ github.ref }}",
                      "WORKFLOW_SHA: ${{ github.sha }}",
                      'if [ "$USE_V111_LOCAL_CODEQL" = true ]; then',
                      '[ "$RUN_ATTEMPT" != 1 ]',
                      'git show "${WORKFLOW_SHA}:scripts/release_codeql_erdmaid_111.py" > "$RUNNER_TEMP/release_codeql_erdmaid_111.py"',
                      'git show "${WORKFLOW_SHA}:scripts/release-codeql-erdmaid-111/approval.json" > "$RUNNER_TEMP/v111-approval.json"',
                      "Verify current v1.1.1 owner approval before publication"):
            self.assertIn(token, publish_job)
        # The proof source check keeps its original deadline semantics. Both
        # publication-boundary checks require live approval and a bounded launch window.
        self.assertEqual(
            publish_job.count('python3 "$RUNNER_TEMP/release_codeql_erdmaid_111.py" check-approval "$RUNNER_TEMP/v111-approval.json"'),
            1,
        )
        self.assertEqual(
            publish_job.count('python3 "$RUNNER_TEMP/release_codeql_erdmaid_111.py" check-publication-approval "$RUNNER_TEMP/v111-approval.json"'),
            2,
        )
        header = publish_job.split("\n    steps:", 1)[0]
        self.assertEqual(re.findall(r"(?m)^      issues: (read)\b.*$", header), ["read"])
        self.assertEqual(re.findall(r"(?m)^    timeout-minutes: ([0-9]+)$", header),
                         [str(alternative.PUBLICATION_JOB_TIMEOUT_MINUTES)])
        steps = publish_job.split("\n      - name: ")[1:]
        names = [step.split("\n", 1)[0] for step in steps]
        pre_lock = "Verify current v1.1.1 owner approval before publication"
        lock = "Lock publication identity"
        pre_publish = "Re-verify current v1.1.1 owner approval immediately before publication"
        publish = "Publish verified artifact to JetBrains Marketplace"
        self.assertEqual(names[names.index(pre_lock) + 1], lock)
        self.assertEqual(names[names.index(lock) + 1], pre_publish)
        self.assertEqual(names[names.index(pre_publish) + 1], publish)
        scope = "if: ${{ steps.state.outputs.publish == 'true' && github.event_name == 'workflow_dispatch' && inputs.use_v111_local_codeql }}"
        command = 'run: python3 "$RUNNER_TEMP/release_codeql_erdmaid_111.py" check-publication-approval "$RUNNER_TEMP/v111-approval.json"'
        for name in (pre_lock, pre_publish):
            with self.subTest(name=name):
                step = steps[names.index(name)]
                self.assertIn(scope, step)
                self.assertIn(command, step)
                self.assertIn("GH_TOKEN: ${{ github.token }}", step)
                self.assertNotIn("continue-on-error", step)

    def fake_hosted(self):
        event = "a" * 40
        manifest_run = {
            "id": 301, "path": ".github/workflows/codeql.yml", "workflow_id": 300,
            "head_branch": "main", "event": "workflow_dispatch", "head_sha": event,
            "head_repository": {"full_name": self.repo}, "display_title": gate.RUN_PREFIX + self.sha,
            "run_attempt": 1, "status": "completed", "conclusion": "failure",
        }
        checks = ["Verify exact protected-main candidate", "Verify exact checkout",
                  "Verify protected-main ancestry", "Record analyzed source"]
        success = checks + ["Analyze", "Retain exact-source raw SARIF",
                            "Verify protected-main ancestry after analysis",
                            "Fail closed on invalid or High/Critical security evidence"]
        jobs = [
            {"name": gate.GUARD_JOB, "conclusion": "success", "status": "completed"},
            {"name": "java-lts / resolve", "conclusion": "success", "status": "completed"},
            {"name": "CodeQL (actions)", "status": "completed", "conclusion": "success",
             "head_sha": event, "steps": [{"name": n, "conclusion": "success"} for n in success]},
            {"name": "CodeQL (java-kotlin)", "status": "completed", "conclusion": "failure",
             "id": 303, "head_sha": event,
             "steps": [{"name": n, "conclusion": "success"} for n in checks + ["Setup Java", "Initialize CodeQL"]]
             + [{"name": "Analyze", "conclusion": "failure"}]
             + [{"name": n, "conclusion": "skipped"} for n in
                ("Retain exact-source raw SARIF", "Fail closed on invalid or High/Critical security evidence")]},
        ]
        arts = [{"name": f"codeql-{label}{self.sha}-actions", "expired": False, "size_in_bytes": 100,
                 "workflow_run": {"id": 301}} for label in ("source-", "")]
        responses = {
            f"repos/{self.repo}/actions/runs/301": manifest_run,
            f"repos/{self.repo}/contents/.github/workflows/codeql.yml?ref={event}":
                {"sha": alternative.WORKFLOW_BLOB},
            f"repos/{self.repo}/actions/runs/301/jobs?filter=latest&per_page=100":
                {"jobs": jobs, "total_count": len(jobs)},
            f"repos/{self.repo}/actions/runs/301/artifacts?per_page=100":
                {"artifacts": arts, "total_count": len(arts)},
        }
        return responses, jobs, arts, [manifest_run.copy()]

    def check_hosted(self, fake, diagnostic=None, ancestor=0):
        responses, _, _, history = fake
        if diagnostic is None:
            diagnostic = ("[autobuild] Caused by: com.semmle.extractor.java.interceptors."
                          "KotlinInterceptor$KotlinVersionTooRecentError: " + alternative.BASELINE_ERROR).encode()
        with patch.object(gate, "gh_json", side_effect=lambda url: responses[url]), \
             patch.object(gate, "find_runs", return_value=history), \
             patch.object(gate, "intentional_schedule_skip", return_value=False), \
             patch.object(gate, "download") as download, \
             patch.object(gate, "verify_manifest") as verify_manifest, \
             patch.object(alternative, "check", return_value={"language": "actions", "results": 0}) as sarif_check, \
             patch.object(subprocess, "check_output", return_value=diagnostic) as check_output, \
             patch.object(subprocess, "run") as gitrun:
            gitrun.return_value.returncode = ancestor
            verdict = alternative.verify_hosted(self.record, self.repo, 300, gate)
            self.assertEqual(
                [(args[0], args[1], args[2]) for args, _ in download.call_args_list],
                [
                    (301, self.repo, f"codeql-source-{self.sha}-actions"),
                    (301, self.repo, f"codeql-{self.sha}-actions"),
                ],
            )
            verify_manifest.assert_called_once()
            self.assertEqual(verify_manifest.call_args.args[1:], (self.sha, history[0], "actions"))
            sarif_check.assert_called_once()
            self.assertEqual(sarif_check.call_args.args[1:], ("actions", self.sha))
            check_output.assert_called_once_with(
                ["gh", "api", "--allow-escape-sequences", f"repos/{self.repo}/actions/jobs/303/logs"],
                stderr=subprocess.PIPE,
            )
            return verdict

    def test_verified_actions_and_failed_kotlin_are_distinct(self):
        result = self.check_hosted(self.fake_hosted())
        self.assertEqual(result["actions"]["language"], "actions")
        self.assertEqual(result["exact_kotlin_status"], "failure")

    def test_hosted_rejects_bad_failure_identity_and_artifacts(self):
        mods = [
            ("jdk failure", lambda f: f[1][1].update(conclusion="failure")),
            ("native Actions fails", lambda f: f[1][2].update(conclusion="failure")),
            ("unrelated Kotlin failure", lambda f: f[1][3]["steps"][1].update(conclusion="failure")),
            ("native Kotlin never reached Analyze", lambda f: f[1][3]["steps"][-3].update(conclusion="skipped")),
            ("multiple same-source hosted runs", lambda f: f[3].append(dict(f[3][0], id=999))),
            ("untrusted Actions artifact", lambda f: f[2][1]["workflow_run"].update(id=999)),
            ("expired Actions proof", lambda f: f[2][1].update(expired=True)),
            ("unbound Actions artifact", lambda f: f[2][1].pop("workflow_run")),
            ("changed workflow", lambda f: next(v for k, v in f[0].items() if "/contents/" in k).update(sha="0"*40)),
            ("started from other source", lambda f: f[0][f"repos/{self.repo}/actions/runs/301"].update(display_title="CodeQL source " + "b"*40)),
        ]
        for label, mutate in mods:
            with self.subTest(case=label):
                fake = self.fake_hosted()
                mutate(fake)
                with self.assertRaises(ValueError):
                    self.check_hosted(fake)
        for kwargs in ({"diagnostic": b"Build could not compile for an unrelated reason"},
                       {"diagnostic": alternative.BASELINE_ERROR.encode()}, {"ancestor": 1}):
            with self.subTest(case=kwargs), self.assertRaises(ValueError):
                self.check_hosted(self.fake_hosted(), **kwargs)

    def test_missing_or_unproven_local_bundle_fails_before_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "release tree"):
                alternative.verify_local(Path(temp), lambda *x: "0" * 40)
            with self.assertRaisesRegex(ValueError, "missing or different original evidence"):
                alternative.verify_local(Path(temp), lambda *x: alternative.TREE)


def self_test():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ScopedDiagnosticTest)
    suite_runner.run_suite(suite)


if __name__ == "__main__":
    self_test()
