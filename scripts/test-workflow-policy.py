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
    head_ref="ci/ordinary",
    in_repo_head="true",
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
            "HEAD_REF": head_ref,
            "IN_REPO_HEAD": in_repo_head,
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
        ("full-branch-product", None, write_file("src/Example.kt", "class Example\n"), {"head_ref": "ci/full-e2e/host-proof"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("full-branch-docs", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof/docs"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("full-branch-and-label", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "request_full": "true"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("draft-full-branch", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "is_draft": "true"},
         {"docs_only": "false", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("nearby-prefix-ordinary-docs", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e-extra/host-proof"},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("case-different-prefix-ordinary-docs", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/FULL-E2E/host-proof"},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("bare-prefix-not-a-full-branch", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e"},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("empty-suffix-not-a-full-branch", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/"},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("full-branch-literal-ref-data", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/quote'&literal"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("missing-head-ref-ordinary-docs", None, write_file("docs/README.md", "updated\n"), {"head_ref": ""},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("fork-full-looking-branch-ordinary-docs", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "in_repo_head": "false"},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("fork-full-looking-branch-labeled", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "in_repo_head": "false", "request_full": "true"},
         {"docs_only": "false", "full_qualification": "true", "extended_required": "true", "host_api_evidence": "true", "starter_e2e": "true"}),
        ("missing-source-repo-no-namespace-opt-in", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "in_repo_head": ""},
         {"docs_only": "true", "full_qualification": "false", "extended_required": "false", "host_api_evidence": "false", "starter_e2e": "false"}),
        ("fork-checkout-failure-still-full", None, write_file("docs/README.md", "updated\n"), {"head_ref": "ci/full-e2e/host-proof", "in_repo_head": "false", "checkout_outcome": "failure"},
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
    print(f"ok: validation scope git-merge fixtures ({len(expected_cases)} cases)")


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


def check_idea_host_receipt_fixtures():
    """Exercise the actual workflow receipt and gate scripts, without Gradle or an IDE."""
    checker = runpy.run_path(CHECKER)
    workflow = Path(ROOT, ".github/workflows/build.yml").read_text(encoding="utf-8")
    jobs = checker["read_jobs"](workflow)

    def shell(job, name):
        step = checker["release_named_step"](jobs[job], name)
        return "\n".join(checker["release_shell_lines"](step)) + "\n"

    receipt = shell("test", "Confirm IDEA host API evidence")
    outcomes = {
        "CONTROLS_OUTCOME": "success", "CLEANUP_OUTCOME": "success",
        "TEST_OUTCOME": "success", "INVENTORY_OUTCOME": "success",
        "UPLOAD_OUTCOME": "success", "ARTIFACT_ID": "123",
    }
    files = ("idea-home.txt", "target-evidence.txt", "api-inventory.json")
    receipt_cases = [("successful proof and upload", {}, None, True)]
    for key in outcomes:
        receipt_cases.append((f"missing {key}", {key: ""}, None, False))
    receipt_cases.extend([
        ("failed Test", {"TEST_OUTCOME": "failure"}, None, False),
        ("skipped inventory", {"INVENTORY_OUTCOME": "skipped"}, None, False),
        ("cancelled upload", {"UPLOAD_OUTCOME": "cancelled"}, None, False),
        ("invalid artifact id", {"ARTIFACT_ID": "0"}, None, False),
        ("malformed artifact id", {"ARTIFACT_ID": "1/2"}, None, False),
    ])
    receipt_cases.extend((f"missing {file}", {}, file, False) for file in files)

    for name, changes, missing, valid in receipt_cases:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / "build/reports/hostApiEvidence/idea"
            evidence.mkdir(parents=True)
            for file in files:
                if file != missing:
                    (evidence / file).write_text("synthetic fixture\n", encoding="utf-8")
            output = root / "github-output"
            output.write_text("", encoding="utf-8")
            result = subprocess.run(
                ["bash", "-c", receipt], cwd=root, capture_output=True, text=True,
                env={**os.environ, **outcomes, **changes, "GITHUB_OUTPUT": str(output)},
                check=False,
            )
            expected_output = "verified=true\n" if valid else ""
            if (result.returncode == 0) != valid or output.read_text() != expected_output:
                raise AssertionError(f"IDEA receipt {name}: {result.returncode} {result.stderr}")
    print(f"ok: IDEA receipt actual shell {len(receipt_cases)} cases")

    gate = shell("mergeGate", "Require every merge-gate component to succeed")
    full = {
        "EVENT_NAME": "push", "SCOPE_RESULT": "success", "DOCS_ONLY": "false",
        "FULL_QUALIFICATION": "true", "EXTENDED_REQUIRED": "true", "BUILD_RESULT": "success",
        "TEST_RESULT": "success", "VERIFY_RESULT": "success",
        "WORKFLOW_STATIC_ANALYSIS_RESULT": "success",
        "DEPENDENCY_SUBMISSION_VALIDATION_RESULT": "skipped", "DEPENDENCY_REVIEW_RESULT": "skipped",
        "HOST_API_REQUIRED": "true", "HOST_API_RESULT": "success", "IDEA_HOST_VERIFIED": "true",
        "STARTER_E2E_REQUIRED": "true", "STARTER_E2E_RESULT": "success",
    }
    pr = {
        "EVENT_NAME": "pull_request",
        "DEPENDENCY_SUBMISSION_VALIDATION_RESULT": "success", "DEPENDENCY_REVIEW_RESULT": "success",
    }
    fast = {
        **pr, "FULL_QUALIFICATION": "false", "EXTENDED_REQUIRED": "false",
        "HOST_API_REQUIRED": "false", "STARTER_E2E_REQUIRED": "false",
        "VERIFY_RESULT": "skipped", "HOST_API_RESULT": "skipped", "STARTER_E2E_RESULT": "skipped",
        "IDEA_HOST_VERIFIED": "",
    }
    gate_cases = [
        ("full push", {}, True),
        ("full manual", {"EVENT_NAME": "workflow_dispatch"}, True),
        ("full PR label or fail-closed diff fallback", pr, True),
        ("fast or draft PR", fast, True),
        ("docs-only or draft docs PR", {**fast, "DOCS_ONLY": "true"}, True),
        ("missing applicable IDEA receipt", {"IDEA_HOST_VERIFIED": ""}, False),
        ("invalid applicable IDEA receipt", {"IDEA_HOST_VERIFIED": "false"}, False),
        ("failed Test despite receipt", {"TEST_RESULT": "failure"}, False),
        ("skipped DataGrip despite IDEA receipt", {"HOST_API_RESULT": "skipped"}, False),
        ("failed Starter despite receipt", {"STARTER_E2E_RESULT": "failure"}, False),
        ("full route contradictory docs scope", {"DOCS_ONLY": "true"}, False),
        ("unknown host applicability", {"HOST_API_REQUIRED": ""}, False),
        ("unexpected IDEA receipt on fast route", {**fast, "IDEA_HOST_VERIFIED": "true"}, False),
        ("unexpected nonempty IDEA receipt on docs route", {**fast, "DOCS_ONLY": "true", "IDEA_HOST_VERIFIED": "false"}, False),
        ("unexpected DataGrip result on fast route", {**fast, "HOST_API_RESULT": "success"}, False),
        ("host scope diverges from full", {"HOST_API_REQUIRED": "false", "IDEA_HOST_VERIFIED": ""}, False),
    ]
    for name, changes, valid in gate_cases:
        result = subprocess.run(
            ["bash", "-c", gate], env={**os.environ, **full, **changes},
            capture_output=True, text=True, check=False,
        )
        if (result.returncode == 0) != valid:
            raise AssertionError(f"IDEA gate {name}: {result.returncode} {result.stdout} {result.stderr}")
    print(f"ok: IDEA Merge Gate actual shell {len(gate_cases)} cases")


def check_full_qualification_intent_mutations():
    build = ".github/workflows/build.yml"
    def mutate(name, old, new):
        expect_failure(name, lambda root: replace(os.path.join(root, build), old, new),
                       "full qualification intent binding differs")

    mutate("full branch intent must use PR head ref",
           "HEAD_REF: ${{ github.event.pull_request.head.ref }}",
           "HEAD_REF: ${{ github.event.pull_request.base.ref }}")
    mutate("full branch intent removed",
           ' || ( "${IN_REPO_HEAD:-false}" == true && "${HEAD_REF:-}" == ci/full-e2e/?* )', "")
    mutate("full branch intent cannot weaken label selection",
           ' || ( "${IN_REPO_HEAD:-false}" == true',
           ' && ( "${IN_REPO_HEAD:-false}" == true')
    mutate("full branch intent cannot authorize forks",
           '"${IN_REPO_HEAD:-false}" == true && ', "")
    mutate("full branch intent same-repository binding must use head repo",
           "github.event.pull_request.head.repo.full_name == github.repository",
           "github.event.pull_request.base.repo.full_name == github.repository")
    mutate("full branch intent requires exact namespace",
           '== ci/full-e2e/?*', '== ci/full-e2e*')
    mutate("full branch intent may not interpolate ref into shell source",
           '"${HEAD_REF:-}" == ci/full-e2e/?*',
           '"${{ github.event.pull_request.head.ref }}" == ci/full-e2e/?*')
    mutate("full branch intent must retain existing label",
           "contains(github.event.pull_request.labels.*.name, 'run-full-e2e')",
           "contains(github.event.pull_request.labels.*.name, 'other')")
    mutate("full branch intent must retain draft policy",
           '[ "${IS_DRAFT:-false}" = true ]', '[ "${IS_DRAFT:-false}" = false ]')
    expect_failure(
        "metadata must not schedule a second full label event",
        lambda root: replace(os.path.join(root, ".github", "labeler.yml"),
                             "area:docs:", "run-full-e2e:"),
        "full qualification intent must not be applied by metadata automation",
    )


def check_idea_host_policy_mutations():
    """Reject actual workflow edits that could duplicate or weaken the full-route proof."""
    build = ".github/workflows/build.yml"
    host = ".github/workflows/host-api-evidence.yml"
    full = "${{ needs.scope.outputs.docs_only == 'false' && needs.scope.outputs.host_api_evidence == 'true' }}"
    fast = "${{ needs.scope.outputs.docs_only != 'true' && needs.scope.outputs.host_api_evidence == 'false' }}"
    def mutate(name, path, old, new):
        expect_failure(name, lambda root: replace(os.path.join(root, path), old, new),
                       "IDEA host co-location contract")

    mutate("IDEA full test loses task-specific rerun", build,
           "run: ./gradlew --no-daemon check test --rerun", "run: ./gradlew --no-daemon check")
    mutate("IDEA full test reruns all compiler dependencies", build,
           "run: ./gradlew --no-daemon check test --rerun", "run: ./gradlew --no-daemon check --rerun-tasks")
    mutate("IDEA full test guard overlaps fast route", build,
           f"id: full-tests\n        if: {full}", f"id: full-tests\n        if: {fast}")
    mutate("IDEA fast check also runs full route", build,
           f"if: {fast}\n        run: ./gradlew --no-daemon check",
           "if: ${{ needs.scope.outputs.docs_only != 'true' }}\n        run: ./gradlew --no-daemon check")
    mutate("IDEA evidence cleanup omitted", build,
           "run: rm -rf build/reports/hostApiEvidence/idea build/test-results/test",
           "run: echo stale")
    mutate("IDEA inventory wrong per-class XML", build,
           "--verify-idea-junit build/test-results/test/TEST-com.algorist.erdmaid.host.DatabaseHostApiPathTest.xml",
           "--verify-idea-junit build/test-results/test/TEST-unrelated.xml")
    mutate("IDEA inventory outcome may be masked", build,
           "id: idea-host-inventory\n", "id: idea-host-inventory\n        continue-on-error: true\n")
    mutate("IDEA controls omitted", build,
           "run: python3 scripts/test_database_host_api_inventory.py", "run: echo skipped")
    mutate("IDEA diagnostic upload loses always", build,
           "if: ${{ always() && needs.scope.outputs.docs_only == 'false' && needs.scope.outputs.host_api_evidence == 'true' }}",
           f"if: {full}")
    mutate("IDEA artifact identity changes", build,
           "name: idea-host-api-evidence\n", "name: unrelated-host-evidence\n")
    mutate("IDEA receipt forged artifact id", build,
           "ARTIFACT_ID: ${{ steps.idea-host-upload.outputs.artifact-id }}", "ARTIFACT_ID: 1")
    mutate("IDEA receipt masks failed test", build, 'test "$outcome" = success || exit 1', "true")
    mutate("IDEA receipt omits fresh files", build,
           'test -s "build/reports/hostApiEvidence/idea/$file" || exit 1', "true")
    mutate("IDEA Test output replaced with constant", build,
           "idea_host_verified: ${{ steps.idea-host-receipt.outputs.verified }}", "idea_host_verified: true")
    mutate("IDEA Gate output bypassed", build,
           "IDEA_HOST_VERIFIED: ${{ needs.test.outputs.idea_host_verified }}", "IDEA_HOST_VERIFIED: true")
    mutate("IDEA Gate accepts missing applicable receipt", build,
           'if [ "$DOCS_ONLY" != false ] || [ "$IDEA_HOST_VERIFIED" != true ]; then',
           'if [ "$DOCS_ONLY" != false ]; then')
    mutate("IDEA Gate drops independent DataGrip", build,
           'require_conditional "Host API Evidence" "$HOST_API_REQUIRED" "$HOST_API_RESULT"',
           'echo "DataGrip optional"')
    mutate("IDEA duplicate Gradle invocation restored", host,
           "run: python3 scripts/test_database_host_api_inventory.py",
           "run: ./gradlew --no-daemon test --tests com.algorist.erdmaid.host.DatabaseHostApiPathTest")
    mutate("IDEA co-location loses DataGrip 2026.3 guard", host,
           "run: python3 scripts/datagrip_host_api_evidence.py --release 2026.3",
           "run: echo skipped")
    mutate("IDEA artifact id validation omitted", build,
           '[[ "$ARTIFACT_ID" =~ ^[1-9][0-9]*$ ]] || exit 1', "true")

    def reorder(root):
        path = Path(root, build)
        text = path.read_text(encoding="utf-8")
        start = text.index("      - name: Clean prior IDEA host API evidence\n")
        end = text.index("      # Exactly one native Gradle invocation", start)
        block = text[start:end]
        text = text[:start] + text[end:]
        destination = text.index("      - name: Collect exact IDEA host API evidence\n")
        path.write_text(text[:destination] + block + text[destination:], encoding="utf-8")
    expect_failure("IDEA cleanup reordered after fresh tests", reorder, "IDEA host co-location contract")


def main():
    check_readme_packaging_scope()
    check_gradle_seed_input_paths(ROOT)
    check_qodana_full_provenance_binding(ROOT)
    baseline = run(ROOT)
    if baseline.returncode != 0:
        print(baseline.stdout + baseline.stderr, file=sys.stderr)
        return 1

    check_publisher_step_policy_fixtures()
    check_idea_host_receipt_fixtures()
    check_full_qualification_intent_mutations()
    check_idea_host_policy_mutations()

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
