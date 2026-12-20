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
        ).returncode

    def test_exact_pair_either_order(self):
        self.assertEqual(self.verify("DB", "IU"), 0)
        self.assertEqual(self.verify("IU", "DB"), 0)

    def test_duplicate_cannot_replace_distinct_required_host(self):
        self.assertNotEqual(self.verify("DB", "DB"), 0)
        self.assertNotEqual(self.verify("DB", "IU", "IU"), 0)

    def test_missing_host_fails(self):
        self.assertNotEqual(self.verify("IU"), 0)
        self.assertNotEqual(self.verify(), 0)

    def test_unexpected_host_fails_even_with_expected_pair(self):
        self.assertNotEqual(self.verify("IU", "DB", "PY"), 0)
        self.assertNotEqual(self.verify("IU", "PY"), 0)

    def test_wrong_version_fails(self):
        self.manifest.write_text(self.manifest.read_text().replace(VERSION, "0.0.0-wrong"))
        self.assertNotEqual(self.verify("DB", "IU"), 0)


if __name__ == "__main__":
    unittest.main()
