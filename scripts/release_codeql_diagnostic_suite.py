"""Offline test runner for the exact one-release CodeQL diagnostic fixture.

The gate remains an importable production module; its explicit self-test uses
unittest's named-suite loader rather than spawning another Python interpreter
or importing the diagnostic test module as a production dependency.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from release_codeql_erdmaid_111 import PRIVATE_PROOF_ENV

FIXTURE_MODULE = "test_release_codeql_erdmaid_111"
GATE_MODULE = "release_codeql_gate"
FAILURE = "one-release CodeQL diagnostic negative controls failed"


def require_origin(name: str, expected: Path, *, loaded: bool) -> None:
    module = sys.modules.get(name)
    if module is None and not loaded:
        return
    origin = getattr(module, "__file__", None)
    if not isinstance(origin, str) or Path(origin).resolve() != expected:
        raise ValueError(f"Unexpected diagnostic module origin: {name}")


def run_suite(suite: unittest.TestSuite) -> None:
    if suite.countTestCases() == 0:
        raise ValueError("one-release CodeQL diagnostic suite is empty")
    with patch.dict(os.environ):
        os.environ.pop(PRIVATE_PROOF_ENV, None)
        result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful():
        raise ValueError(FAILURE)


def self_test() -> None:
    directory = Path(__file__).resolve().parent
    expected = {name: directory / f"{name}.py" for name in (FIXTURE_MODULE, GATE_MODULE)}
    for name, path in expected.items():
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or ambiguous diagnostic module: {name}")
        require_origin(name, path, loaded=False)

    # Anchor ordinary unittest imports to the exact sibling sources even for
    # an imported gate. Reject a previously cached foreign module instead of
    # silently replacing it. Both scopes are restored after the test run.
    loader = unittest.TestLoader()
    with patch.dict(os.environ), patch.object(sys, "path", [str(directory), *sys.path]):
        os.environ.pop(PRIVATE_PROOF_ENV, None)
        suite = loader.loadTestsFromName(f"{FIXTURE_MODULE}.ScopedDiagnosticTest")
        if loader.errors:
            raise ValueError("one-release CodeQL diagnostic suite could not be loaded")
        for name, path in expected.items():
            require_origin(name, path, loaded=True)
        run_suite(suite)
