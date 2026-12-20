"""Exercise the same CLI that gates packaged Starter host evidence."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify-starter-host-evidence.py"
FIXTURE = ROOT / "src" / "integrationTest" / "resources" / "starter-fixture.properties"
VERSION = "0.0.0-e2e-example"
PREFIX = "ERDMAID_E2E_PLUGIN id=com.algorist.erdmaid"
EVIDENCE_REJECTION = (
    "Starter evidence rejected: expected exactly one matching packaged-plugin marker for each configured Starter IDE\n"
)


class StarterEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.manifest = Path(self.scratch.name) / "manifest"
        self.log = Path(self.scratch.name) / "log"
        self.manifest.write_text(FIXTURE.read_text() + f"plugin_version={VERSION}\n")
        self.fixture = next(
            line.split("=", 1)[1] for line in FIXTURE.read_text().splitlines()
            if line.startswith("fixture_revision=")
        )

    def verify(self, *products):
        self.log.write_text(
            "Gradle diagnostics\n" + "".join(
                f"     {PREFIX} version={VERSION} fixture_revision={self.fixture} product={host}\n"
                for host in products
            )
        )
        return subprocess.run(
            [sys.executable, str(SCRIPT), "log", str(self.manifest), str(self.log)],
            check=False, capture_output=True, text=True,
        )

    def assert_evidence_rejected(self, *products):
        result = self.verify(*products)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, EVIDENCE_REJECTION)

    def test_exact_pair_either_order(self):
        self.assertEqual(self.verify("DB", "IU").returncode, 0)
        self.assertEqual(self.verify("IU", "DB").returncode, 0)

    def test_duplicate_cannot_replace_distinct_required_host(self):
        self.assert_evidence_rejected("DB", "DB")
        self.assert_evidence_rejected("DB", "IU", "IU")

    def test_missing_host_fails(self):
        self.assert_evidence_rejected("IU")
        self.assert_evidence_rejected()

    def test_unexpected_host_fails_even_with_expected_pair(self):
        self.assert_evidence_rejected("IU", "DB", "PY")
        self.assert_evidence_rejected("IU", "PY")

    def test_wrong_version_fails(self):
        self.manifest.write_text(self.manifest.read_text().replace(VERSION, "0.0.0-wrong"))
        self.assert_evidence_rejected("DB", "IU")


    def test_log_mode_requires_path(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "log", str(self.manifest)],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)
        self.assertTrue(result.stderr.endswith("error: log mode requires a log path\n"), result.stderr)


if __name__ == "__main__":
    unittest.main()
