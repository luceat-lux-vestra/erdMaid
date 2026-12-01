#!/usr/bin/env python3
"""Negative fixtures proving the erdMaid workflow policy fails closed."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHECKER = os.path.join(HERE, "check-workflow-policy.py")


def run(root):
    return subprocess.run(
        [sys.executable, CHECKER, "--root", root],
        capture_output=True, text=True, check=False)


def copy_tree(destination):
    shutil.copytree(os.path.join(ROOT, ".github"), os.path.join(destination, ".github"))
    shutil.copy2(os.path.join(ROOT, "qodana.yml"), os.path.join(destination, "qodana.yml"))
    shutil.copy2(os.path.join(ROOT, "gradle.properties"), os.path.join(destination, "gradle.properties"))


def expect_failure(name, mutate, token):
    with tempfile.TemporaryDirectory() as temp:
        root = os.path.join(temp, "repo")
        os.makedirs(root)
        copy_tree(root)
        mutate(root)
        result = run(root)
        output = result.stdout + result.stderr
        if result.returncode == 0 or token not in output:
            raise AssertionError(f"{name}: expected {token!r}, got {result.returncode}: {output}")
        print(f"ok: {name}")


def replace(path, old, new):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if old not in text:
        raise AssertionError(f"fixture anchor not found: {path}: {old!r}")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace(old, new, 1))


def replace_regex(path, pattern, new):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    updated, count = re.subn(pattern, new, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise AssertionError(f"fixture regex anchor count={count}: {path}: {pattern!r}")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(updated)

def expect_success(name, mutate):
    with tempfile.TemporaryDirectory() as temp:
        root = os.path.join(temp, "repo")
        os.makedirs(root)
        copy_tree(root)
        mutate(root)
        result = run(root)
        output = result.stdout + result.stderr
        if result.returncode != 0:
            raise AssertionError(f"{name}: expected success, got {result.returncode}: {output}")
        print(f"ok: {name}")


def write_ephemeral_fixture(root, owner="issue #201", retire="remove when bounded research concludes"):
    path = os.path.join(root, ".github", "workflows", "research-lifecycle-fixture.yml")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            f"# lifecycle-owner: {owner}\n"
            f"# lifecycle-retire: {retire}\n"
            "name: Research Lifecycle Fixture\n\n"
            "on:\n"
            "  workflow_dispatch:\n\n"
            "permissions:\n"
            "  contents: read\n\n"
            "concurrency:\n"
            "  group: research-lifecycle-fixture\n"
            "  cancel-in-progress: true\n\n"
            "jobs:\n"
            "  probe:\n"
            "    runs-on: ubuntu-latest\n"
            "    timeout-minutes: 5\n"
            "    steps:\n"
            "      - run: echo fixture\n"
        )



def check_qodana_full_provenance_binding(root):
    path = os.path.join(root, ".github", "workflows", "qodana-full.yml")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if re.search(r'"qodana_action":\s*"JetBrains/qodana-action@[0-9a-f]{40}"', text):
        raise AssertionError("Qodana provenance duplicates an action SHA instead of deriving workflow authority")
    for token in (
        'workflow_sha = os.environ["GITHUB_WORKFLOW_SHA"]',
        'os.environ["GITHUB_WORKFLOW_REF"]',
        '"qodana_action": qodana_action',
        '"qodana_image": qodana_image',
        'config_text = config.read_text(encoding="utf-8")',
        'git", "show"',
    ):
        if token not in text:
            raise AssertionError(f"Qodana provenance binding missing {token!r}")
    if re.search(r'"qodana_image":\s*"jetbrains/qodana-', text):
        raise AssertionError("Qodana provenance must derive the linter from exact source config")
    print("ok: Qodana provenance derives action and linter identity from exact sources")


def check_gradle_seed_input_paths(root):
    """Only inputs that can affect the protected-main Gradle cache trigger a seed."""
    seed_path = os.path.join(root, ".github", "workflows", "gradle-cache-seed.yml")
    with open(seed_path, encoding="utf-8") as handle:
        workflow = handle.read()
    header = workflow.split("\njobs:", 1)[0]
    assert "    branches: [ main ]" in header
    assert "  workflow_dispatch:" in header
    paths = re.findall(r"(?m)^      - '([^']+)'$", header)
    expected = [
        ".github/workflows/gradle-cache-seed.yml",
        "build.gradle.kts", "settings.gradle.kts",
        "gradle.properties", ".github/workflows/java-lts.yml", "gradle/**",
    ]
    if paths != expected:
        raise AssertionError(f"cache seed input path drift: {paths!r} != {expected!r}")
    for forbidden in ("gradlew", "src/**", "docs/**", ".github/workflows/build.yml", "**"):
        if forbidden in paths:
            raise AssertionError(f"cache seed should not run on unrelated inputs: {forbidden}")
    print("ok: dependency-only Gradle cache seed trigger")



def check_ready_for_review_fast_evidence_fallback(root):
    """Exercise the actual workflow shell, not a duplicated policy predicate."""
    path = os.path.join(root, ".github", "workflows", "build.yml")
    with open(path, encoding="utf-8") as handle:
        workflow = handle.read()
    scripts = re.findall(
        r"(?ms)^      - name: Reuse exact-SHA Fast evidence\n"
        r".*?^        run: \|\n(.*?)"
        r"(?=^      - name: Fetch Sources)",
        workflow,
    )
    if len(scripts) != 2:
        raise AssertionError(f"expected Build and Test evidence steps; found {len(scripts)}")

    fake_gh = r'''#!/usr/bin/env python3
import json
import os
import sys

args = " ".join(sys.argv[1:])
if "/contents/.github/workflows/build.yml?" in args:
    print("same-workflow-blob")
elif "/actions/workflows/build.yml/runs?" in args:
    print(json.dumps({"workflow_runs": [{
        "id": 1234,
        "head_sha": os.environ["EXPECTED_SHA"],
        "event": "pull_request",
        "status": "completed",
        "conclusion": os.environ["MOCK_RUN_CONCLUSION"]
    }]}))
elif "/actions/runs/1234/jobs?" in args:
    print(json.dumps({"jobs": [{
        "name": os.environ["EXPECTED_JOB"],
        "status": "completed",
        "conclusion": os.environ.get("MOCK_JOB_CONCLUSION", "success")
    }]}))
else:
    print(f"unexpected mock gh command: {args}", file=sys.stderr)
    sys.exit(2)
'''

    for name, source in zip(("Build", "Test"), scripts):
        body = textwrap.dedent(source)
        with tempfile.TemporaryDirectory() as temp:
            gh = os.path.join(temp, "gh")
            with open(gh, "w", encoding="utf-8") as handle:
                handle.write(fake_gh)
            os.chmod(gh, 0o755)
            for conclusion, job_conclusion, expected_rc, expected_output in (
                ("cancelled", "success", 0, "reuse=false"),
                ("success", "success", 0, "reuse=true"),
                ("failure", "success", 1, ""),
                ("success", "failure", 1, ""),
            ):
                output_path = os.path.join(temp, "result")
                with open(output_path, "w", encoding="utf-8"):
                    pass
                env = os.environ.copy()
                env.update({
                    "PATH": temp + os.pathsep + env.get("PATH", ""),
                    "GH_TOKEN": "mock",
                    "BASE_SHA": "b" * 40,
                    "EXPECTED_SHA": "a" * 40,
                    "EXPECTED_JOB": name,
                    "SAME_REPOSITORY": "true",
                    "GITHUB_REPOSITORY": "luceat-lux-vestra/erdMaid",
                    "GITHUB_RUN_ID": "9999",
                    "GITHUB_OUTPUT": output_path,
                    "MOCK_RUN_CONCLUSION": conclusion,
                    "MOCK_JOB_CONCLUSION": job_conclusion,
                })
                result = subprocess.run(
                    ["bash", "-c", body],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )
                with open(output_path, encoding="utf-8") as handle:
                    outputs = handle.read()
                if (result.returncode == 0) != (expected_rc == 0):
                    raise AssertionError(
                        f"{name}/{conclusion}/{job_conclusion}: rc={result.returncode}\n"
                        + result.stdout + result.stderr
                    )
                if expected_output and expected_output not in outputs:
                    raise AssertionError(
                        f"{name}/{conclusion}/{job_conclusion}: expected {expected_output!r}, "
                        f"got {outputs!r}"
                    )
                if expected_rc != 0 and "reuse=true" in outputs:
                    raise AssertionError(
                        f"{name}/{conclusion}/{job_conclusion}: failed evidence was reused"
                    )
        print(f"ok: {name} cancelled-run fallback, success reuse, failure fail-closed")

def main():
    check_ready_for_review_fast_evidence_fallback(ROOT)
    check_gradle_seed_input_paths(ROOT)
    check_qodana_full_provenance_binding(ROOT)
    baseline = run(ROOT)
    if baseline.returncode != 0:
        print(baseline.stdout + baseline.stderr, file=sys.stderr)
        return 1

    expect_success(
        "ephemeral workflow with lifecycle metadata",
        lambda root: write_ephemeral_fixture(root),
    )
    expect_failure(
        "ephemeral workflow missing lifecycle owner",
        lambda root: write_ephemeral_fixture(root, owner=""),
        "lacks non-empty # lifecycle-owner:",
    )
    expect_failure(
        "ephemeral workflow missing retirement condition",
        lambda root: write_ephemeral_fixture(root, retire=""),
        "lacks non-empty # lifecycle-retire:",
    )

    expect_failure(
        "renamed required job",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    name: Merge Gate\n",
            "    name: Merge Gate renamed\n",
        ),
        "does not match job name",
    )
    expect_failure(
        "missing required job",
        lambda root: replace(
            os.path.join(root, ".github/merge-gate-policy.json"),
            '"job": "mergeGate"',
            '"job": "missing"',
        ),
        "missing job",
    )
    expect_failure(
        "path-filtered required workflow",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "  pull_request:\n",
            "  pull_request:\n    paths:\n      - 'src/**'\n",
        ),
        "path-filtered",
    )
    expect_failure(
        "merge gate without always",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    if: ${{ always() }}\n",
            "    if: ${{ github.event_name == 'pull_request' }}\n",
        ),
        "must use exact always()",
    )
    expect_failure(
        "merge gate missing component",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    needs: [ scope, build, test, inspect, verify, staticAnalysis, dependencySubmissionValidation, dependencyReview, hostApiEvidence, starterE2E ]\n",
            "    needs: [ scope, build, test, verify, staticAnalysis, dependencySubmissionValidation, dependencyReview, hostApiEvidence, starterE2E ]\n",
        ),
        "expected needs",
    )
    expect_success(
        "inspect job accepts immutable Qodana release advancement",
        lambda root: replace_regex(
            os.path.join(root, ".github/workflows/build.yml"),
            r"^        uses: JetBrains/qodana-action@[0-9a-f]{40} # v[^\n]+$",
            "        uses: JetBrains/qodana-action@" + ("f" * 40) + " # v2099.1.2",
        ),
    )
    expect_failure(
        "inspect job missing pinned Qodana action",
        lambda root: replace_regex(
            os.path.join(root, ".github/workflows/build.yml"),
            r"^        uses: JetBrains/qodana-action@[0-9a-f]{40} # v[^\n]+$",
            "        run: echo qodana-removed",
        ),
        "Inspect code contract missing",
    )
    expect_failure(
        "inspect job missing SARIF verifier",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "          python3 .github/scripts/check-qodana-sarif.py \\\n",
            "          python3 -c 'print(\"verifier removed\")' \\\n",
        ),
        "Inspect code contract missing",
    )
    expect_failure(
        "merge gate missing inspect result env",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "          INSPECT_RESULT: ${{ needs.inspect.result }}\n",
            "",
        ),
        "must expose Inspect code result",
    )
    expect_failure(
        "merge gate missing inspect aggregation",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            '            "Inspect code=$INSPECT_RESULT" \\\n',
            "",
        ),
        "must aggregate Inspect code result",
    )
    expect_failure(
        "merge gate missing dependency-submission result env",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "          DEPENDENCY_SUBMISSION_VALIDATION_RESULT: ${{ needs.dependencySubmissionValidation.result }}\n",
            "",
        ),
        "must expose dependencySubmissionValidation result",
    )
    expect_failure(
        "merge gate does not aggregate dependency-submission result",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            '            "Dependency submission PR validation=$DEPENDENCY_SUBMISSION_VALIDATION_RESULT" \\\n',
            "",
        ),
        "must aggregate dependencySubmissionValidation result",
    )
    expect_failure(
        "unaudited target trigger",
        lambda root: replace(
            os.path.join(root, ".github/merge-gate-policy.json"),
            '"job": "mergeGate"',
            '"job": "mergeGate",\n      "trigger": "pull_request_target"',
        ),
        "must not use pull_request_target",
    )
    expect_failure(
        "mutable action ref",
        lambda root: replace_regex(
            os.path.join(root, ".github/workflows/build.yml"),
            r"actions/checkout@[0-9a-f]{40}",
            "actions/checkout@v7",
        ),
        "mutable action ref",
    )
    expect_failure(
        "non-reusable job without timeout",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    uses: $/.github/workflows/host-api-evidence.yml\n",
            "    runs-on: ubuntu-latest\n",
        ),
        "has no timeout-minutes",
    )
    expect_failure(
        "Qodana workflow overrides native linter config",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "args: --project-dir . --repository-root . --clear-cache",
            "args: --project-dir . --repository-root . --image jetbrains/qodana-jvm-community:latest --clear-cache",
        ),
        "duplicates Qodana linter authority",
    )
    expect_failure(
        "Qodana mutable config image",
        lambda root: replace_regex(
            os.path.join(root, "qodana.yml"),
            r"^linter: jetbrains/qodana-jvm-community:[^\n]+$",
            "linter: jetbrains/qodana-jvm-community:latest",
        ),
        "one explicit versioned",
    )
    expect_success(
        "Qodana version changes through native config only",
        lambda root: replace_regex(
            os.path.join(root, "qodana.yml"),
            r"^linter: jetbrains/qodana-jvm-community:[^\n]+$",
            "linter: jetbrains/qodana-jvm-community:2099.1",
        ),
    )
    expect_failure(
        "Gradle validation masked",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "run: ./gradlew --no-daemon check",
            "run: ./gradlew --no-daemon check || true",
        ),
        "masks Gradle validation failure",
    )
    expect_failure(
        "retired retry wrapper restored",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "./gradlew --no-daemon check",
            "python3 scripts/gradle_check_gate.py check",
        ),
        "restored retired Gradle retry wrapper",
    )
    expect_failure(
        "Java latest patch disabled",
        lambda root: replace(os.path.join(root, ".github/workflows/codeql.yml"),
                             "check-latest: true", "check-latest: false"),
        "Java lifecycle resolver/patch policy drift",
    )
    expect_failure(
        "Java runtime bypasses live resolver",
        lambda root: replace(os.path.join(root, ".github/workflows/host-api-evidence.yml"),
                             "java-version: ${{ inputs.java_lts }}", "java-version: 99"),
        "Java lifecycle resolver/patch policy drift",
    )
    expect_failure(
        "Java workflow missing from ownership scope",
        lambda root: replace(os.path.join(root, ".github/dependency-update-policy.json"),
                             ',\n        ".github/workflows/starter-e2e.yml"', ''),
        "Java lifecycle ownership scope differs",
    )
    expect_failure(
        "ARM64 runner differs from owner",
        lambda root: replace_regex(os.path.join(root, ".github/workflows/qodana-full.yml"),
                                   r"^    runs-on: ubuntu-\d{2}[.]\d{2}-arm$", "    runs-on: ubuntu-99.04-arm"),
        "ARM64 lifecycle label drift",
    )
    expect_failure(
        "static Java file restored",
        lambda root: open(os.path.join(root, ".java-version"), "w", encoding="utf-8").write("25\n"),
        "Java lifecycle must use the canonical live resolver",
    )
    expect_failure(
        "resolver tampered",
        lambda root: replace(os.path.join(root, ".github/workflows/java-lts.yml"),
                             "timeout-minutes: 2", "timeout-minutes: 3"),
        "Java lifecycle canonical resolver identity drift",
    )
    expect_failure(
        "historical Qodana uses candidate selector",
        lambda root: replace(os.path.join(root, ".github/workflows/qodana-full.yml"),
                             "java-version: ${{ needs.java-lts.outputs.major }}", "java-version-file: .qodana-source/.java-version"),
        "Java lifecycle resolver/patch policy drift",
    )
    expect_failure(
        "Starter forwarding replaced with static version",
        lambda root: replace(os.path.join(root, ".github/workflows/starter-e2e-dispatch.yml"),
                             "java_lts: ${{ needs.java-lts.outputs.major }}", "java_lts: '25'"),
        "Java lifecycle forwarded input drift",
    )
    expect_failure(
        "resolver permission widened",
        lambda root: replace(os.path.join(root, ".github/workflows/starter-e2e-dispatch.yml"),
                             "    permissions: {}", "    permissions: write-all"),
        "Java lifecycle exact resolver call drift",
    )
    expect_failure(
        "Qodana target diverges from supported IDE class target",
        lambda root: replace(os.path.join(root, "qodana.yml"),
                             'projectJDK: "25"', 'projectJDK: "29"'),
        "plugin Java target compatibility authority drift",
    )
    expect_failure(
        "actionlint adapter differs from owner",
        lambda root: replace_regex(os.path.join(root, ".github/actionlint.yaml"),
                                   r"^    - ubuntu-\d{2}[.]\d{2}-arm$", "    - ubuntu-99.04-arm"),
        "actionlint ARM64 compatibility adapter differs",
    )
    print("all workflow-policy fixtures passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
