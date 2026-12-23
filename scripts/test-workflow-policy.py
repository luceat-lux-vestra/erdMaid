#!/usr/bin/env python3
"""Negative fixtures proving the erdMaid workflow policy fails closed."""

import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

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
    path = os.path.join(root, ".github", "workflows", "qodana-scan.yml")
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



def extract_scope_step_script():
    workflow = Path(ROOT, ".github/workflows/build.yml").read_text(encoding="utf-8")
    marker = "      - name: Select validation scope\n"
    section = workflow.split(marker, 1)[1].split("\n  # Compile the plugin", 1)[0]
    run_block = section.split("        run: |\n", 1)[1]
    lines = []
    for line in run_block.splitlines():
        if not line:
            lines.append("")
        elif line.startswith("          "):
            lines.append(line[10:])
        else:
            break
    return "\n".join(lines) + "\n"


def run_scope_step_on_repo(
    repo_dir,
    base_sha,
    head_sha,
    merge_sha,
    is_draft="false",
    event_name="pull_request",
    request_full="false",
    checkout_outcome="success",
):
    bash_bin = shutil.which("bash")
    if not bash_bin:
        raise AssertionError("bash executable not found")
    with tempfile.TemporaryDirectory() as tmp:
        script_path = Path(tmp, "scope.sh")
        script_path.write_text(extract_scope_step_script(), encoding="utf-8")
        out_path = Path(tmp, "github-output")
        out_path.write_text("", encoding="utf-8")
        env = os.environ.copy()
        env.update({
            "EVENT_NAME": event_name,
            "BASE_SHA": base_sha,
            "HEAD_SHA": head_sha,
            "MERGE_SHA": merge_sha,
            "CHECKOUT_OUTCOME": checkout_outcome,
            "IS_DRAFT": is_draft,
            "REQUEST_FULL": request_full,
            "RUNNER_TEMP": tmp,
            "GITHUB_OUTPUT": str(out_path),
        })
        subprocess.run([bash_bin, str(script_path)], cwd=repo_dir, env=env, check=True, capture_output=True, text=True)
        outputs = {}
        for line in out_path.read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            outputs[key] = value
        return outputs


def git_run(repo_dir, *args):
    git_bin = shutil.which("git")
    if not git_bin:
        raise AssertionError("git executable not found")
    result = subprocess.run(
        [git_bin, *args], cwd=repo_dir, check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def check_readme_packaging_scope():
    def create_fixture(main_setup, pr_setup, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp, "repo")
            repo.mkdir()
            git_run(repo, "init", "-b", "main")
            git_run(repo, "config", "user.name", "Test")
            git_run(repo, "config", "user.email", "test@example.com")
            for rel, content in (
                ("README.md", "initial\n"),
                ("docs/README.md", "docs\n"),
                ("CONTRIBUTING.md", "contrib\n"),
                (".github/ISSUE_TEMPLATE/example.md", "line1\nline2\n"),
            ):
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            git_run(repo, "add", ".")
            git_run(repo, "commit", "-m", "init")
            git_run(repo, "checkout", "-b", "pr")
            pr_setup(repo)
            git_run(repo, "add", "-A")
            git_run(repo, "commit", "-m", "pr change")
            head_sha = git_run(repo, "rev-parse", "HEAD")
            git_run(repo, "checkout", "main")
            if main_setup is not None:
                main_setup(repo)
                git_run(repo, "add", "-A")
                git_run(repo, "commit", "-m", "main change")
            base_sha = git_run(repo, "rev-parse", "HEAD")
            git_run(repo, "merge", "--no-ff", "--no-edit", head_sha)
            merge_sha = git_run(repo, "rev-parse", "HEAD")
            return run_scope_step_on_repo(repo, base_sha, head_sha, merge_sha, **kwargs)

    def write_file(rel, content):
        def _apply(repo):
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return _apply

    def rename_template_on_main(repo):
        dest = repo / "src/test/resources/example.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        (repo / ".github/ISSUE_TEMPLATE/example.md").rename(dest)

    expected_cases = [
        ("README.md", None, write_file("README.md", "updated\n"), {},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("docs/README.md", None, write_file("docs/README.md", "updated\n"), {},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("CONTRIBUTING.md", None, write_file("CONTRIBUTING.md", "updated\n"), {},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("src/Example.kt-fast-pr", None, write_file("src/Example.kt", "class Example\n"), {},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("run-full-e2e-label", None, write_file("docs/README.md", "updated\n"), {"request_full": "true"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("push-main-full", None, write_file("docs/README.md", "updated\n"), {"event_name": "push"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("checkout-failure-fail-closed", None, write_file("docs/README.md", "updated\n"), {"checkout_outcome": "failure"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("draft-defers-extended", None, write_file("src/Example.kt", "class Example\n"), {"is_draft": "true"},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("draft-run-full-e2e-defers", None, write_file("src/Example.kt", "class Example\n"), {"is_draft": "true", "request_full": "true"},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("template-renamed-on-main", rename_template_on_main, write_file(".github/ISSUE_TEMPLATE/example.md", "line1\nline2-pr\n"), {},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
    ]
    for name, main_setup, pr_setup, kwargs, expected in expected_cases:
        actual = create_fixture(main_setup, pr_setup, **kwargs)
        if actual != expected:
            raise AssertionError(f"unexpected scope outputs for {name}: {actual!r} != {expected!r}")
    print("ok: validation scope git-merge fixtures")


def check_publisher_step_policy_fixtures():
    policy = runpy.run_path(CHECKER)
    check = policy["check_publisher_step_contract"]
    describe = policy["publisher_step"]
    prefix = "  fixture:\n    steps:\n"
    contract = (
        describe("Fixture one", env=False),
        describe("Fixture two", "fixture-condition", env=False),
        describe("Fixture three", "fixture-approval", identity="receipt", env=False),
    )
    steps = [
        "      - name: Fixture one\n        run: echo fixture\n",
        "      - name: Fixture two\n        if: fixture-condition\n        run: echo fixture\n",
        "      - name: Fixture three\n        id: receipt\n        if: fixture-approval\n        run: echo fixture\n",
    ]

    def expect_rejected(name, example):
        try:
            check(prefix + "".join(example), contract)
        except ValueError as err:
            if "required Marketplace publisher fatal-step policy" not in str(err):
                raise
        else:
            raise AssertionError("unexpected synthetic publisher control accepted")
        print(f"ok: {name}")

    check(prefix + "".join(steps), contract)
    print("ok: canonical synthetic publisher steps")
    check(prefix + "".join(steps) + "        # continue-on-error: not configured\n", contract)
    print("ok: synthetic publisher comment is not a field")
    for index in range(len(steps)):
        for field in ("continue-on-error", '"continue-on-error"'):
            example = steps.copy()
            example[index] += f"        {field}: false\n"
            expect_rejected(f"synthetic publisher step {index + 1} rejects noncanonical field", example)
    expect_rejected("synthetic publisher contract requires full inventory", steps[:2])
    expect_rejected("synthetic publisher contract requires reviewed order", steps[::-1])
    expect_rejected("synthetic publisher contract rejects duplicate steps", steps + steps[:1])
    for index, (expected, alternative) in enumerate((
            ("        run:", "        if: fixture-condition\n        run:"),
            ("        if: fixture-condition\n", ""),
            ("        if: fixture-approval", "        if: fixture-condition"),
    )):
        example = steps.copy()
        example[index] = example[index].replace(expected, alternative, 1)
        expect_rejected(f"synthetic publisher step {index + 1} enforces its guard class", example)
    example = steps.copy()
    example[1] = example[1].replace("if: fixture-condition", "if: unrelated-fixture")
    expect_rejected("synthetic publisher contract rejects unreviewed guard", example)
    example = steps.copy()
    example[2] = example[2].replace("id: receipt", "id: other-receipt")
    expect_rejected("synthetic publisher contract retains output identity", example)


def main():
    check_readme_packaging_scope()
    check_gradle_seed_input_paths(ROOT)
    check_qodana_full_provenance_binding(ROOT)
    baseline = run(ROOT)
    if baseline.returncode != 0:
        print(baseline.stdout + baseline.stderr, file=sys.stderr)
        return 1

    check_publisher_step_policy_fixtures()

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
            "    name: ${{ github.event.action == 'labeled' && github.event.label.name != 'run-full-e2e' && 'Unrelated label' || 'Merge Gate' }}\n",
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
            "    if: ${{ always() && (github.event.action != 'labeled' || github.event.label.name == 'run-full-e2e') }}\n",
            "    if: ${{ github.event_name == 'pull_request' }}\n",
        ),
        "must use exact always()",
    )
    expect_failure(
        "merge gate literal name with label skip",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    name: ${{ github.event.action == 'labeled' && github.event.label.name != 'run-full-e2e' && 'Unrelated label' || 'Merge Gate' }}\n",
            "    name: Merge Gate\n",
        ),
        "must use exact always()",
    )
    expect_failure(
        "merge gate missing component",
        lambda root: replace(
            os.path.join(root, ".github/workflows/build.yml"),
            "    needs: [ scope, build, test, verify, staticAnalysis, dependencySubmissionValidation, dependencyReview, hostApiEvidence, starterE2E ]\n",
            "    needs: [ scope, build, test, staticAnalysis, dependencySubmissionValidation, dependencyReview, hostApiEvidence, starterE2E ]\n",
        ),
        "expected needs",
    )
    expect_success(
        "shared scanner accepts immutable Qodana release advancement",
        lambda root: replace_regex(
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            r"^        uses: JetBrains/qodana-action@[0-9a-f]{40} # v[^\n]+$",
            "        uses: JetBrains/qodana-action@" + ("f" * 40) + " # v2099.1.2",
        ),
    )
    expect_failure(
        "shared scanner missing pinned Qodana action",
        lambda root: replace_regex(
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            r"^        uses: JetBrains/qodana-action@[0-9a-f]{40} # v[^\n]+$",
            "        run: echo qodana-removed",
        ),
        "required Qodana scanner contract missing",
    )
    expect_failure(
        "shared scanner uses event instead of exact candidate revision",
        lambda root: replace(
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            "QODANA_REVISION: ${{ inputs.candidate_sha }}",
            "QODANA_REVISION: ${{ github.sha }}",
        ),
        "required Qodana scanner contract missing",
    )
    expect_failure(
        "shared scanner omits candidate revision override",
        lambda root: replace(
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            "        env:\n          QODANA_REVISION: ${{ inputs.candidate_sha }}\n",
            "",
        ),
        "required Qodana scanner contract missing",
    )
    expect_failure(
        "shared scanner missing SARIF verifier",
        lambda root: replace(
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            "python3 .github/scripts/check-qodana-sarif.py",
            "python3 -c 'print(0)'",
        ),
        "required Qodana scanner contract missing",
    )
    expect_failure(
        "release bypasses Qodana dependency",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "needs: [ codeql_preflight, qodana_preflight, java-lts ]",
            "needs: [ codeql_preflight, java-lts ]",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "release loses explicit mandatory Qodana success guard",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.java-lts.result == 'success' }}",
            "    if: ${{ !cancelled() }}",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "release publication condition omits mandatory Qodana success",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.qodana_preflight.result == 'success' && needs.java-lts.result == 'success' }}",
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.java-lts.result == 'success' }}",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "release Publisher may continue after mandatory failure",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.qodana_preflight.result == 'success' && needs.java-lts.result == 'success' }}",
            "    if: ${{ always() }}",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "release accepts failed optional proof",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'false:skipped|true:success) ;;',
            'false:skipped|true:success|true:failure) ;;',
        ),
        "required Marketplace optional proof-state contract",
    )
    expect_failure(
        "release optional proof requires the reviewed selector",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'case "$LOCAL_PROOF_REQUESTED:$LOCAL_PROOF_RESULT" in',
            'case fixture in',
        ),
        "required Marketplace optional proof-state contract",
    )
    expect_failure(
        "release terminal gate requires the reviewed disposition selector",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'case "$DISPOSITION" in',
            'case fixture in',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release Publisher disposition requires the reviewed selector",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'case "$PUBLISH_REQUIRED:$COMPLETE_OUTCOME" in',
            'case fixture in',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate shell may not contain unreviewed commands",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          [ "$CODEQL_RESULT" = success ] &&\n',
            '          : # fixture\n          [ "$CODEQL_RESULT" = success ] &&\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release Publisher requires the disposition rejection arm",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '            *) echo "::error::Publication did not reach a verified terminal state."; exit 1 ;;\n',
            '',
        ),
        "required Marketplace terminal release gate",
    )
    expect_success(
        "release canonical literal shell tolerates an empty line",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          case "$DISPOSITION" in\n',
            '\n          case "$DISPOSITION" in\n',
        ),
    )
    expect_failure(
        "release terminal gate lacks Publisher result",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "needs: [ codeql_v111_local_proof, codeql_preflight, qodana_preflight, java-lts, publish ]",
            "needs: [ codeql_v111_local_proof, codeql_preflight, qodana_preflight, java-lts ]",
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate masks failures",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      - name: Require successful release prerequisites and verified publication\n',
            '      - name: Require successful release prerequisites and verified publication\n        continue-on-error: true\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate skips mandatory failures",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      - name: Require successful release prerequisites and verified publication\n',
            '      - name: Require successful release prerequisites and verified publication\n        if: success()\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate requires the complete mandatory success conjunction",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          [ "$CODEQL_RESULT" = success ] &&\n',
            '          [ "$CODEQL_RESULT" = success ] ||\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate requires the mandatory failure handler",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '              echo "::error::Required Marketplace release job did not succeed."\n              exit 1\n',
            '              echo "::error::Required Marketplace release job did not succeed."\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate accepts no publication result",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'published|verified-existing) ;;',
            'published|verified-existing|pending) ;;',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal gate grants credentials",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '    timeout-minutes: 5\n    permissions: {}\n',
            '    timeout-minutes: 5\n    permissions: {}\n    environment: jetbrains-marketplace\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release terminal result cannot be supplied by a comment and substituted value",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          PUBLISH_RESULT: ${{ needs.publish.result }}',
            '          # PUBLISH_RESULT: ${{ needs.publish.result }}\n          PUBLISH_RESULT: success',
        ),
        "required Marketplace active terminal gate binding",
    )
    expect_failure(
        "release terminal disposition requires its active output binding",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          DISPOSITION: ${{ needs.publish.outputs.disposition }}',
            '          # DISPOSITION: ${{ needs.publish.outputs.disposition }}\n          DISPOSITION: published',
        ),
        "required Marketplace active terminal gate binding",
    )
    expect_failure(
        "release rejects duplicate terminal binding",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          PUBLISH_RESULT: ${{ needs.publish.result }}',
            '          PUBLISH_RESULT: ${{ needs.publish.result }}\n          PUBLISH_RESULT: ${{ needs.publish.result }}',
        ),
        "required Marketplace active binding",
    )
    expect_failure(
        "release normal preflight requires active optional-proof state",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          LOCAL_PROOF_RESULT: ${{ needs.codeql_v111_local_proof.result }}',
            '          # LOCAL_PROOF_RESULT: ${{ needs.codeql_v111_local_proof.result }}\n          LOCAL_PROOF_RESULT: skipped',
        ),
        "required Marketplace optional proof-state contract",
    )
    expect_failure(
        "release Publisher disposition requires actual completion state",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          COMPLETE_OUTCOME: ${{ steps.publication-complete.outcome }}',
            '          # COMPLETE_OUTCOME: ${{ steps.publication-complete.outcome }}\n          COMPLETE_OUTCOME: success',
        ),
        "required Marketplace active release-source or disposition binding",
    )
    expect_failure(
        "release Publisher job output requires actual terminal step output",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      disposition: ${{ steps.terminal.outputs.disposition }}',
            '      # disposition: ${{ steps.terminal.outputs.disposition }}\n      disposition: published',
        ),
        "required Marketplace active release-source or disposition binding",
    )
    expect_failure(
        "release Qodana requires active candidate source binding",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      candidate_sha: ${{ needs.codeql_preflight.outputs.candidate_sha }}',
            '      # candidate_sha: ${{ needs.codeql_preflight.outputs.candidate_sha }}\n      candidate_sha: invalid',
        ),
        "required Marketplace active release-source or disposition binding",
    )
    expect_failure(
        "release Publisher requires active exact-source binding",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          QODANA_SOURCE_SHA: ${{ needs.qodana_preflight.outputs.candidate_sha }}',
            '          # QODANA_SOURCE_SHA: ${{ needs.qodana_preflight.outputs.candidate_sha }}\n          QODANA_SOURCE_SHA: invalid',
        ),
        "required Marketplace active release-source or disposition binding",
    )
    expect_failure(
        "release rejects duplicate mandatory dependencies",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '    needs: [ codeql_preflight, java-lts ]',
            '    needs: [ codeql_preflight, java-lts, java-lts ]',
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "release Publisher terminal step may not mask failure",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      - name: Record verified publication disposition\n',
            '      - name: Record verified publication disposition\n        continue-on-error: true\n',
        ),
        "required Marketplace terminal release gate",
    )
    expect_failure(
        "release must actively upload its completion receipt",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-published.json"\n',
            '',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release receipt cannot be satisfied by an inactive command",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-published.json"\n',
            '          # gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-published.json"\n',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release receipt must derive published state from pending identity",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '.publication_state = "published"',
            '.publication_state = "pending"',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release pending identity lock must remain present",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '          gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-identity.json"\n',
            '',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release verified artifact publication command must remain present",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            './gradlew publishPlugin -x signPlugin -PbuildVersion="$RELEASE_VERSION"',
            'echo "fixture"',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release verified signed asset upload must remain present",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '        run: gh release upload "$RELEASE_TAG" "$RELEASE_ARTIFACT"',
            '        run: echo fixture',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release receipt requires the exact signed artifact digest check",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '[ "$actual" = "$EXPECTED_SHA256" ]',
            'echo fixture',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release publication scalar cannot have an unreviewed continuation",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '        run: ./gradlew publishPlugin -x signPlugin -PbuildVersion="$RELEASE_VERSION"\n',
            '        run: ./gradlew publishPlugin -x signPlugin -PbuildVersion="$RELEASE_VERSION"\n          --info\n',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release signed upload scalar cannot have an unreviewed continuation",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '        run: gh release upload "$RELEASE_TAG" "$RELEASE_ARTIFACT"\n',
            '        run: gh release upload "$RELEASE_TAG" "$RELEASE_ARTIFACT"\n          fixture\n',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release pending identity must contain the recovery digest",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '              artifact_sha256: $sha,\n',
            '',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release pending identity must bind the reviewed source",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '              commit: $commit,\n',
            '              commit: $version,\n',
        ),
        "required Marketplace publication receipt command",
    )
    expect_failure(
        "release workflow must not override canonical publication defaults",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'permissions:\n  contents: read\n',
            'defaults:\n  run:\n    shell: bash\n\npermissions:\n  contents: read\n',
        ),
        "required Marketplace publication inherited defaults contract",
    )
    expect_failure(
        "release publisher must not override canonical publication defaults",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '  publish:\n',
            '  publish:\n    defaults:\n      run:\n        shell: bash\n',
        ),
        "required Marketplace publication inherited defaults contract",
    )
    expect_failure(
        "release publisher rejects noncanonical defaults key",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '  publish:\n',
            '  publish:\n    "defaults":\n      run:\n        shell: bash\n',
        ),
        "required Marketplace publication inherited defaults contract",
    )
    expect_success(
        "release defaults mentioned only in comments do not change execution context",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '  publish:\n',
            '  publish:\n    # defaults: not configured\n',
        ),
    )
    expect_failure(
        "release receipt sequence cannot contain unexpected intervening steps",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            '      - name: Publish verified artifact to JetBrains Marketplace\n',
            '      - name: Fixture step\n        run: echo fixture\n\n'
            '      - name: Publish verified artifact to JetBrains Marketplace\n',
        ),
        "required Marketplace publication receipt contract",
    )
    expect_failure(
        "release mandatory publication condition cannot have a continuation",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.qodana_preflight.result == 'success' && needs.java-lts.result == 'success' }}\n",
            "    if: ${{ !cancelled() && needs.codeql_preflight.result == 'success' && needs.qodana_preflight.result == 'success' && needs.java-lts.result == 'success' }}\n"
            "      fixture\n",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "manual candidate bypasses Qodana dependency",
        lambda root: replace(
            os.path.join(root, ".github/workflows/marketplace-candidate.yml"),
            "needs: [ java-lts, qodana_preflight ]",
            "needs: [ java-lts ]",
        ),
        "required Qodana release preflight",
    )
    expect_failure(
        "manual candidate skips early version validation",
        lambda root: replace(
            os.path.join(root, ".github/workflows/marketplace-candidate.yml"),
            "validate_candidate_version: true",
            "validate_candidate_version: false",
        ),
        "must validate version before full Qodana",
    )
    expect_failure(
        "release accepts mismatched Qodana source",
        lambda root: replace(
            os.path.join(root, ".github/workflows/release.yml"),
            'test "$tag_sha" = "$QODANA_SOURCE_SHA"',
            "true",
        ),
        "required Qodana release preflight",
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
            '          require_conditional "Dependency submission PR validation" "$pr_only_required" "$DEPENDENCY_SUBMISSION_VALIDATION_RESULT"\n',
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
            os.path.join(root, ".github/workflows/qodana-scan.yml"),
            "args: --project-dir .qodana-source --repository-root .qodana-source --clear-cache",
            "args: --project-dir .qodana-source --repository-root .qodana-source --image jetbrains/qodana-jvm-community:latest --clear-cache",
        ),
        "duplicates Qodana linter authority",
    )
    expect_failure(
        "Qodana profile inspection override",
        lambda root: replace(
            os.path.join(root, "qodana.yml"),
            "  name: qodana.recommended",
            "  name: qodana.recommended\n  inspections:\n    - inspection: Example\n      enabled: false",
        ),
        "reviewed inspection profile without overrides",
    )
    expect_failure(
        "Qodana duplicate profile",
        lambda root: replace(
            os.path.join(root, "qodana.yml"),
            "profile:\n  name: qodana.recommended",
            "profile:\n  name: qodana.recommended\nprofile:\n  name: other",
        ),
        "unique plain top-level keys",
    )
    expect_failure(
        "Qodana product-source exclusion",
        lambda root: replace(
            os.path.join(root, "qodana.yml"),
            "      - .qodana",
            "      - .qodana\n      - src/main/kotlin",
        ),
        "exclude only its generated analysis workspace",
    )
    expect_failure(
        "Qodana restricted inclusion",
        lambda root: replace(
            os.path.join(root, "qodana.yml"),
            "exclude:\n",
            "include:\n  - name: Example\nexclude:\n",
        ),
        "unreviewed top-level options",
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
        lambda root: replace(os.path.join(root, ".github/workflows/qodana-scan.yml"),
                             "java-version: ${{ inputs.java_lts }}", "java-version-file: .qodana-source/.java-version"),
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
    expect_failure(
        "diagnostic runner job differs from workflow",
        lambda root: replace(os.path.join(root, ".github/dependency-update-policy.json"),
                             '"job": "diagnostic"', '"job": "renamed-diagnostic"'),
        "diagnostic runner job or runs-on label differs from workflow",
    )
    expect_failure(
        "diagnostic runner registration missing while workflow exists",
        lambda root: replace(os.path.join(root, ".github/dependency-update-policy.json"),
                             '"id": "erdmaid-111-diagnostic-linux-x64"', '"id": "other-runner"'),
        "diagnostic runner registration missing",
    )
    expect_failure(
        "diagnostic runner label not hosted Ubuntu x64",
        lambda root: replace(os.path.join(root, ".github/dependency-update-policy.json"),
                             '"label": "ubuntu-26.04"', '"label": "self-hosted"'),
        "diagnostic runner provenance registration drift",
    )
    expect_failure(
        "diagnostic runner source redirected to another workflow",
        lambda root: replace(os.path.join(root, ".github/dependency-update-policy.json"),
                             '"source": ".github/workflows/erdmaid-111-codeql-diagnostic.yml",\n      "source_paths": [\n        ".github/workflows/erdmaid-111-codeql-diagnostic.yml"\n      ],\n      "strategy": "UPDATE_PR",\n      "authority": "https://github.com/actions/runner-images"',
                             '"source": ".github/workflows/build.yml",\n      "source_paths": [\n        ".github/workflows/build.yml"\n      ],\n      "strategy": "UPDATE_PR",\n      "authority": "https://github.com/actions/runner-images"'),
        "diagnostic runner provenance registration drift",
    )
    print("all workflow-policy fixtures passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
