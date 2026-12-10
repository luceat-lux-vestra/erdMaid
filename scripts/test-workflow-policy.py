#!/usr/bin/env python3
"""Negative fixtures proving the erdMaid workflow policy fails closed."""

import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import textwrap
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



def fast_evidence_bindings(workflow):
    """Bind fixtures to the actual workflow job, producer and consumer declarations."""
    def one(pattern, source, description):
        matches = re.findall(pattern, source, re.MULTILINE)
        if len(matches) != 1:
            raise AssertionError(f"expected one {description}; found {len(matches)}")
        return matches[0]

    def field(block, key, indent):
        return one(rf"^{' ' * indent}{re.escape(key)}: ([^\n]+)$", block, key)

    def body(block):
        return textwrap.dedent(one(r"(?s)^        run: \|\n(.*)$", block, "shell body"))

    bindings = []
    event_env = {
        "BASE_SHA": "${{ github.event.pull_request.base.sha }}",
        "EXPECTED_SHA": "${{ github.event.pull_request.head.sha }}",
        "PR_NUMBER": "${{ github.event.pull_request.number }}",
    }
    for job_id, command in (("build", "./gradlew buildPlugin"),
                            ("test", "./gradlew --no-daemon check")):
        job = one(rf"(?s)^  {job_id}:\n(.*?)(?=^  [\w-]+:[ \t]*\n|\Z)",
                  workflow, f"{job_id} job")
        name = field(job, "name", 4)
        steps = re.findall(r"(?ms)^      - name: ([^\n]+)\n(.*?)(?=^      - name: |\Z)", job)
        if len({label for label, _ in steps}) != len(steps):
            raise AssertionError(f"{name}: ambiguous step names")
        by_name = dict(steps)
        reuse = by_name.get("Reuse exact-SHA Fast evidence", "")
        work = field(reuse, "EXPECTED_WORK_STEP", 10)
        proof_names = [label for label in by_name if label.startswith("Verify merge composition ")]
        if len(proof_names) != 1 or work not in by_name or field(reuse, "EXPECTED_JOB", 10) != name:
            raise AssertionError(f"{name}: producer/consumer identity drift")
        proof_name = proof_names[0]
        proof = by_name[proof_name]
        checkout = by_name.get("Fetch Sources", "")
        if field(by_name[work], "run", 8) != command:
            raise AssertionError(f"{name}: bound work step is not the actual Gradle validation")
        labels = list(by_name)
        if not labels.index("Fetch Sources") < labels.index(proof_name) < labels.index(work):
            raise AssertionError(f"{name}: checkout/proof/work order drift")
        for key, value in event_env.items():
            if field(reuse, key, 10) != value or field(proof, key, 10) != value:
                raise AssertionError(f"{name}: {key} event binding drift")
        if field(reuse, "SAME_REPOSITORY", 10) != "${{ github.event.pull_request.head.repo.full_name == github.repository }}":
            raise AssertionError(f"{name}: same-repository binding drift")
        fresh_guard = field(checkout, "if", 8)
        for step in (proof, by_name[work]):
            if field(step, "if", 8) != fresh_guard or re.search(r"^        continue-on-error:", step, re.MULTILINE):
                raise AssertionError(f"{name}: producer execution guard drift")
        template = proof_name
        for key, value in {"GITHUB_SHA": "${{ github.sha }}", **event_env}.items():
            if template.count(value) != 1:
                raise AssertionError(f"{name}: missing or duplicate proof binding {key}")
            template = template.replace(value, f"${key}")
        consumer = body(reuse)
        if "${{" in template or one(r'^proof="([^"\n]+)"$', consumer, "consumer proof") != template:
            raise AssertionError(f"{name}: producer/consumer proof name drift")
        bindings.append((name, work, consumer, body(proof), template))
    if bindings[0][2:] != bindings[1][2:]:
        raise AssertionError("Build and Test composition policy diverged")
    return bindings


def check_fast_evidence_binding_drift(workflow):
    """Mutate actual declarations; a stale fixture must never conceal drift."""
    mutations = (
        ("job", "    name: Build\n", "    name: Renamed Build\n"),
        ("work", "      - name: Build plugin\n", "      - name: Renamed build\n"),
        ("work-binding", "          EXPECTED_WORK_STEP: Build plugin\n", "          EXPECTED_WORK_STEP: Setup Java\n"),
        ("proof", " PR-${{ github.event.pull_request.number }}\n", " PR-${{ github.event.number }}\n"),
        ("head", "          EXPECTED_SHA: ${{ github.event.pull_request.head.sha }}\n", "          EXPECTED_SHA: ${{ github.sha }}\n"),
        ("consumer", 'proof="Verify merge composition ', 'proof="Wrong composition '),
    )
    for label, old, new in mutations:
        if old not in workflow:
            raise AssertionError(f"missing {label} mutation anchor")
        try:
            fast_evidence_bindings(workflow.replace(old, new, 1))
        except AssertionError:
            pass
        else:
            raise AssertionError(f"{label} binding drift was accepted")
    print(f"ok: producer/consumer binding drift ({len(mutations)} negative controls)")


def check_ready_for_review_fast_evidence_fallback(root):
    """Exercise both actual workflow shells and real Git commit composition."""
    path = os.path.join(root, ".github", "workflows", "build.yml")
    with open(path, encoding="utf-8") as handle:
        workflow = handle.read()
    bindings = fast_evidence_bindings(workflow)
    check_fast_evidence_binding_drift(workflow)

    fake_gh = r'''#!/usr/bin/env bash
set -eu
args="$*"
case "$args" in
  */contents/*)
    if [[ "$CASE" == workflow && "$args" != *"$BASE_SHA"* ]]; then printf 'e%.0s' {1..40}; else printf 'd%.0s' {1..40}; fi; echo;;
  */actions/workflows/*)
    case "$CASE" in api-error) exit 1;; malformed) echo '{'; exit 0;; absent) echo '{"workflow_runs":[]}'; exit 0;; esac
    status=completed; conclusion=success; attempt=2
    [[ "$CASE" != pending ]] || status=in_progress
    [[ "$CASE" != cancelled ]] || conclusion=cancelled
    [[ "$CASE" != failed-run ]] || conclusion=failure
    [[ "$CASE" != invalid-attempt ]] || attempt=0
    jq -nc --arg head "$EXPECTED_SHA" --arg status "$status" --arg conclusion "$conclusion" --argjson attempt "$attempt" '{workflow_runs:[{id:1234,head_sha:$head,event:"pull_request",status:$status,conclusion:$conclusion,run_attempt:$attempt}]}' ;;
  */actions/runs/1234/attempts/2/jobs?per_page=100)
    p=success; w=success; j=success; attempt=2
    case "$CASE" in replay) p=skipped;; skipped-work) w=skipped;; failed-job) j=failure;; wrong-attempt) attempt=1;; esac
    jq -nc --arg name "$EXPECTED_JOB" --arg proof "$MOCK_PROOF" --arg work "$EXPECTED_WORK_STEP" --arg p "$p" --arg w "$w" --arg j "$j" --arg case "$CASE" --argjson attempt "$attempt" '
      {name:$name,status:"completed",conclusion:$j,run_attempt:$attempt,steps:[{name:$proof,status:"completed",conclusion:$p},{name:$work,status:"completed",conclusion:$w}]}
      | if $case=="legacy" then .steps=.["steps"][1:] elif $case=="duplicate" then .steps += [.steps[0]] else . end
      | {jobs: (if $case=="ambiguous-job" then [.,.] else [.] end)}
      | .total_count = ((.jobs | length) + (if $case=="incomplete-jobs" then 1 else 0 end))' ;;
  *) exit 2;;
esac
'''
    cases = {
        "same": (0, "reuse=true"),
        "workflow": (0, "reuse=false"),
        "fork": (0, "reuse=false"),
        "cancelled": (0, "reuse=false"),
        "pending": (0, "reuse=false"),
        "absent": (0, "reuse=false"),
        "api-error": (0, "reuse=false"),
        "malformed": (0, "reuse=false"),
        "changed-base": (0, "reuse=false"),
        "changed-merge": (0, "reuse=false"),
        "other-pr": (0, "reuse=false"),
        "legacy": (0, "reuse=false"),
        "replay": (0, "reuse=false"),
        "duplicate": (0, "reuse=false"),
        "ambiguous-job": (0, "reuse=false"),
        "invalid-attempt": (0, "reuse=false"),
        "wrong-attempt": (0, "reuse=false"),
        "incomplete-jobs": (0, "reuse=false"),
        "failed-run": (1, ""),
        "failed-job": (1, ""),
        "skipped-work": (1, ""),
    }
    with tempfile.TemporaryDirectory() as temp:
        gh = os.path.join(temp, "gh")
        with open(gh, "w", encoding="utf-8") as handle:
            handle.write(fake_gh)
        os.chmod(gh, 0o755)
        for name, work, body, _, template in bindings:
            for case, (expected_rc, expected_output) in cases.items():
                output_path = os.path.join(temp, "result")
                with open(output_path, "w", encoding="utf-8"):
                    pass
                env = os.environ.copy()
                env.update({
                    "PATH": temp + os.pathsep + env.get("PATH", ""),
                    "GH_TOKEN": "mock",
                    "BASE_SHA": "b" * 40,
                    "EXPECTED_SHA": "a" * 40,
                    "GITHUB_SHA": "c" * 40,
                    "PR_NUMBER": "1",
                    "EXPECTED_JOB": name,
                    "EXPECTED_WORK_STEP": work,
                    "SAME_REPOSITORY": "false" if case == "fork" else "true",
                    "GITHUB_REPOSITORY": "fixture/repo",
                    "GITHUB_RUN_ID": "9999",
                    "GITHUB_OUTPUT": output_path,
                    "CASE": case,
                })
                marker_env = env.copy()
                if case == "changed-base":
                    marker_env["BASE_SHA"] = "f" * 40
                if case == "changed-merge":
                    marker_env["GITHUB_SHA"] = "f" * 40
                if case == "other-pr":
                    marker_env["PR_NUMBER"] = "2"
                env["MOCK_PROOF"] = string.Template(template).substitute(marker_env)
                result = subprocess.run(
                    ["bash", "-c", body], env=env, capture_output=True,
                    text=True, check=False, timeout=15,
                )
                with open(output_path, encoding="utf-8") as handle:
                    outputs = handle.read().strip()
                if result.returncode != expected_rc or outputs != expected_output:
                    raise AssertionError(
                        f"{name}/{case}: rc={result.returncode}, outputs={outputs!r}\n"
                        + result.stdout + result.stderr
                    )
            print(f"ok: {name} exact composition reuse ({len(cases)} controls)")

    with tempfile.TemporaryDirectory() as temp:
        repo = os.path.join(temp, "source")
        os.mkdir(repo)

        def git(*args, cwd=repo):
            return subprocess.check_output(
                ["git", *args], cwd=cwd, text=True, stderr=subprocess.DEVNULL,
            ).strip()

        git("init", "--object-format=sha1", "-q")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("commit", "--allow-empty", "-qm", "base")
        base = git("rev-parse", "HEAD")
        tree = git("rev-parse", "HEAD^{tree}")
        head = git("commit-tree", tree, "-p", base, "-m", "head")
        merge = git("commit-tree", tree, "-p", base, "-p", head, "-m", "merge")
        reverse = git("commit-tree", tree, "-p", head, "-p", base, "-m", "reverse")
        git("checkout", "--detach", merge)
        body = bindings[0][3]
        for sha, b, h, valid in (
            (merge, base, head, True),
            (merge, head, base, False),
            (merge, base, base, False),
            (head, base, head, False),
            (reverse, base, head, False),
        ):
            result = subprocess.run(
                ["bash", "-c", body], cwd=repo, capture_output=True,
                env=dict(os.environ, GITHUB_SHA=sha, BASE_SHA=b,
                         EXPECTED_SHA=h, PR_NUMBER="1"),
                check=False, timeout=15,
            )
            if (result.returncode == 0) != valid:
                raise AssertionError(f"unexpected composition verdict for {sha}/{b}/{h}")
        git("checkout", "--detach", head)
        result = subprocess.run(
            ["bash", "-c", body], cwd=repo, capture_output=True,
            env=dict(os.environ, GITHUB_SHA=head, BASE_SHA=base,
                     EXPECTED_SHA=head, PR_NUMBER="1"),
            check=False, timeout=15,
        )
        if result.returncode == 0:
            raise AssertionError("single-parent checkout was accepted")
        git("checkout", "--detach", merge)
        shallow = os.path.join(temp, "shallow")
        git("clone", "--depth=1", Path(repo).as_uri(), shallow)
        if (git("rev-parse", "--is-shallow-repository", cwd=shallow) != "true"
                or git("rev-parse", "HEAD", cwd=shallow) != merge
                or git("rev-list", "--count", "HEAD", cwd=shallow) != "1"):
            raise AssertionError("fixture did not create the exact depth-one checkout")
        result = subprocess.run(
            ["bash", "-c", body], cwd=shallow, capture_output=True,
            env=dict(os.environ, GITHUB_SHA=merge, BASE_SHA=base,
                     EXPECTED_SHA=head, PR_NUMBER="1"),
            check=False, timeout=15,
        )
        if result.returncode != 0:
            raise AssertionError(f"depth-one composition proof rejected: {result.stderr!r}")
    print("ok: exact checkout and ordered merge parents (7 real Git controls, including depth-one)")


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
