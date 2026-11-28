#!/usr/bin/env python3
"""Fail-closed checks for erdMaid's required and staged workflow contexts."""

import argparse
import json
import os
import re
import sys

SHA = re.compile(r"@[0-9a-f]{40}(?:\s+#.*)?$")
JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$", re.MULTILINE)
EPHEMERAL_WORKFLOW = re.compile(r"^(?:research|temporary|tmp|experiment)-.*\.(?:yml|yaml)$", re.IGNORECASE)


def fail(message):
    print(f"WORKFLOW POLICY ERROR: {message}", file=sys.stderr)
    return 1


def read_jobs(text):
    marker = re.search(r"^jobs:\s*$", text, re.MULTILINE)
    if not marker:
        raise ValueError("workflow has no top-level jobs mapping")
    tail = text[marker.end():]
    jobs = {}
    matches = list(JOB.finditer(tail))
    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(tail)
        jobs[match.group(1)] = tail[start:end]
    if not jobs:
        raise ValueError("workflow has no parseable jobs")
    return jobs


def workflow_triggered_on_pr_event(text, event):
    trigger = re.search(r"^on:\s*$", text, re.MULTILINE)
    if not trigger:
        raise ValueError("workflow has no explicit `on:` mapping")
    end = re.search(r"^[^ \t#\r\n].*$", text[trigger.end():], re.MULTILINE)
    block = text[trigger.end(): trigger.end() + end.start() if end else len(text)]
    event_match = re.search(rf"^  {re.escape(event)}:\s*(?:#.*)?$", block, re.MULTILINE)
    if not event_match:
        return False
    event_tail = block[event_match.end():]
    next_event = re.search(r"^  [A-Za-z0-9_-]+:\s*(?:#.*)?$", event_tail, re.MULTILINE)
    event_block = event_tail[:next_event.start()] if next_event else event_tail
    if re.search(r"^    paths(?:-ignore)?:", event_block, re.MULTILINE):
        raise ValueError(f"required workflow uses a path-filtered {event} trigger")
    return True


def check_entries(root, entries, classification):
    for entry in entries:
        workflow_path = os.path.join(root, entry["workflow"])
        if not os.path.isfile(workflow_path):
            raise ValueError(f"{classification} {entry['context']!r} names missing workflow {entry['workflow']}")
        text = open(workflow_path, encoding="utf-8").read()
        jobs = read_jobs(text)
        job = jobs.get(entry["job"])
        if job is None:
            raise ValueError(f"{classification} {entry['context']!r} names missing job {entry['job']!r}")
        name = re.search(r"^    name:\s*(.+?)\s*$", job, re.MULTILINE)
        if not name or name.group(1).strip("\"'") != entry["context"]:
            observed = name.group(1).strip() if name else "<missing>"
            raise ValueError(f"{entry['context']!r} does not match job name {observed!r}")
        if re.search(r"^    continue-on-error:", job, re.MULTILINE):
            raise ValueError(f"{entry['context']!r} can be greened by job policy")

        job_if = re.search(r"^    if:\s*(.+?)\s*$", job, re.MULTILINE)
        job_if_value = job_if.group(1).strip() if job_if else None
        if entry["context"] == "Merge Gate":
            if job_if_value not in {"${{ always() }}", "always()"}:
                raise ValueError("Merge Gate must use exact always() so failed dependencies cannot skip the gate")
            needs = re.search(r"^    needs:\s*\[([^]]+)\]\s*$", job, re.MULTILINE)
            if needs is None:
                raise ValueError("Merge Gate must declare an inline needs list")
            observed_needs = {item.strip() for item in needs.group(1).split(",") if item.strip()}
            expected_needs = {
                "scope", "build", "test", "inspect", "verify", "staticAnalysis",
                "dependencySubmissionValidation", "dependencyReview",
                "hostApiEvidence", "starterE2E",
            }
            if observed_needs != expected_needs:
                raise ValueError(
                    f"Merge Gate expected needs={sorted(expected_needs)!r}, got {sorted(observed_needs)!r}"
                )
            if "INSPECT_RESULT: ${{ needs.inspect.result }}" not in job:
                raise ValueError("Merge Gate must expose Inspect code result")
            if '"Inspect code=$INSPECT_RESULT"' not in job:
                raise ValueError("Merge Gate must aggregate Inspect code result")
            if "DEPENDENCY_SUBMISSION_VALIDATION_RESULT: ${{ needs.dependencySubmissionValidation.result }}" not in job:
                raise ValueError("Merge Gate must expose dependencySubmissionValidation result")
            if '"Dependency submission PR validation=$DEPENDENCY_SUBMISSION_VALIDATION_RESULT"' not in job:
                raise ValueError("Merge Gate must aggregate dependencySubmissionValidation result")
            inspect = jobs.get("inspect")
            if inspect is None:
                raise ValueError("Merge Gate requires missing Inspect code job")
            inspect_name = re.search(r"^    name:\s*(.+?)\s*$", inspect, re.MULTILINE)
            if not inspect_name or inspect_name.group(1).strip("\"'") != "Inspect code":
                raise ValueError("inspect job must publish exact 'Inspect code' name")
            if re.search(r"^    continue-on-error:", inspect, re.MULTILINE):
                raise ValueError("Inspect code cannot be greened by job policy")
            inspect_needs = re.search(r"^    needs:\s*\[([^]]+)\]\s*$", inspect, re.MULTILINE)
            if inspect_needs is None or {
                item.strip() for item in inspect_needs.group(1).split(",") if item.strip()
            } != {"scope"}:
                raise ValueError("Inspect code must depend only on trusted Validation scope")
            qodana_pin = re.search(
                r"^\s*uses:\s*JetBrains/qodana-action@[0-9a-f]{40}\s+#\s+v[0-9A-Za-z][0-9A-Za-z._-]*\s*$",
                inspect,
                re.MULTILINE,
            )
            if qodana_pin is None:
                raise ValueError("Inspect code contract missing immutable JetBrains/qodana-action pin with release metadata")
            required_inspect_tokens = (
                ".github/scripts/check-qodana-sarif.py",
                "needs.scope.outputs.docs_only == 'true'",
                "needs.scope.outputs.docs_only != 'true'",
            )
            for token in required_inspect_tokens:
                if token not in inspect:
                    raise ValueError(f"Inspect code contract missing {token!r}")
        elif job_if_value is not None:
            raise ValueError(f"{entry['context']!r} can be skipped by job policy")

        event = entry.get("trigger", "pull_request")
        if event not in {"pull_request", "pull_request_target"}:
            raise ValueError(f"{entry['context']!r} declares unsupported trigger {event!r}")
        if event == "pull_request_target":
            raise ValueError(f"{entry['context']!r} must not use pull_request_target")
        if not workflow_triggered_on_pr_event(text, event):
            raise ValueError(f"{entry['context']!r} is not emitted on {event}")


def check_ephemeral_workflow_lifecycle(path, text):
    name = os.path.basename(path)
    if not EPHEMERAL_WORKFLOW.match(name):
        return
    header = "\n".join(text.splitlines()[:20])
    if not re.search(r"^# lifecycle-owner:[ \t]*\S[^\r\n]*$", header, re.MULTILINE):
        raise ValueError(f"{name} is ephemeral and lacks non-empty # lifecycle-owner: header metadata")
    if not re.search(r"^# lifecycle-retire:[ \t]*\S[^\r\n]*$", header, re.MULTILINE):
        raise ValueError(f"{name} is ephemeral and lacks non-empty # lifecycle-retire: header metadata")


def check_workflow_security(root):
    workflow_dir = os.path.join(root, ".github", "workflows")
    paths = sorted(
        os.path.join(workflow_dir, name)
        for name in os.listdir(workflow_dir)
        if name.endswith((".yml", ".yaml"))
    )
    if not paths:
        raise ValueError("no workflow files found")
    for path in paths:
        text = open(path, encoding="utf-8").read()
        check_ephemeral_workflow_lifecycle(path, text)
        if not re.search(r"^permissions:(?:\s*\{\})?\s*$", text, re.MULTILINE):
            raise ValueError(f"{os.path.basename(path)} has no supported top-level permissions block")
        for line in text.splitlines():
            if re.search(r"\buses:\s*", line):
                ref = line.split("uses:", 1)[1].split("#", 1)[0].strip()
                if ref.startswith("./"):
                    continue
                if not SHA.search(ref):
                    raise ValueError(f"{os.path.basename(path)} contains mutable action ref {ref!r}")
        jobs = read_jobs(text)
        for job_id, job in jobs.items():
            reusable_call = re.search(r"^    uses:\s*\./", job, re.MULTILINE) is not None
            if not reusable_call and not re.search(r"^    timeout-minutes:\s*[1-9][0-9]*\s*$", job, re.MULTILINE):
                raise ValueError(f"{os.path.basename(path)}:{job_id} has no timeout-minutes")
        if not re.search(r"^concurrency:\s*$", text, re.MULTILINE):
            raise ValueError(f"{os.path.basename(path)} has no concurrency control")

def check_qodana_config_authority(root):
    config_path = os.path.join(root, "qodana.yml")
    with open(config_path, encoding="utf-8") as handle:
        config = handle.read()
    if os.path.exists(os.path.join(root, "qodana.yaml")):
        raise ValueError("competing Qodana configuration")
    entries = re.findall(r"^linter[ \t]*:", config, re.MULTILINE)
    linters = re.findall(
        r"^linter:[ \t]*(jetbrains/qodana-jvm-community:[0-9]{4}\.[0-9]+(?:\.[0-9]+)?)[ \t]*$",
        config, re.MULTILINE,
    )
    if len(entries) != 1 or len(linters) != 1:
        raise ValueError("Qodana config must declare one explicit versioned JVM Community linter")
    if not re.search(r"^profile:[ \t]*\n  name:[ \t]*qodana\.recommended[ \t]*$", config, re.MULTILINE):
        raise ValueError("Qodana config must use the reviewed inspection profile")
    for name in ("build.yml", "qodana-full.yml"):
        with open(os.path.join(root, ".github", "workflows", name), encoding="utf-8") as handle:
            workflow = handle.read()
        # Also reject overrides in folded or multiline args, not just inline.
        active_lines = "\n".join(
            line for line in workflow.splitlines() if not line.lstrip().startswith("#")
        )
        if re.search(r"(?:^|[\s,])--(?:image|linter)(?:[\s,=]|$)", active_lines):
            raise ValueError(f"{name} duplicates Qodana linter authority")


def check_native_gradle_validation(root):
    # Review the executable workflow contract, not a second Gradle wrapper.
    expected = {
        "build.yml": ("run: ./gradlew --no-daemon check", "(set -o pipefail; ./gradlew --no-daemon verifyPlugin 2>&1 | tee"),
        "host-api-evidence.yml": ("run: ./gradlew --no-daemon check",),
        "marketplace-candidate.yml": ("run: ./gradlew --no-daemon check", "run: ./gradlew --no-daemon verifyPlugin"),
        "release.yml": ("./gradlew --no-daemon check", "./gradlew --no-daemon verifyPlugin"),
    }
    for name, commands in expected.items():
        with open(os.path.join(root, ".github", "workflows", name), encoding="utf-8") as handle:
            workflow = handle.read()
        if "scripts/gradle_check_gate.py" in workflow:
            raise ValueError(f"{name} restored retired Gradle retry wrapper")
        for command in commands:
            if workflow.count(command) != 1:
                raise ValueError(f"{name} requires exactly one native Gradle validation: {command}")
        if re.search(r"(?:run:[ \t]+)?\./gradlew --no-daemon (?:check|verifyPlugin)[^\n]*\|\|", workflow):
            raise ValueError(f"{name} masks Gradle validation failure")


def check_dependency_lifecycle(root):
    """Verify native selector consumers and ownership; upstream resolution belongs to EG."""
    with open(os.path.join(root, ".github", "dependency-update-policy.json"), encoding="utf-8") as handle:
        entries = json.load(handle)["entries"]
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("invalid dependency lifecycle registry")
    by_id = {entry.get("id"): entry for entry in entries}
    if len(by_id) != len(entries) or not {"java-lts-major", "github-hosted-linux-arm64"} <= by_id.keys():
        raise ValueError("dependency lifecycle ownership missing or duplicated")
    java, arm = by_id["java-lts-major"], by_id["github-hosted-linux-arm64"]
    for entry in (java, arm):
        if entry.get("strategy") != "UPDATE_PR" or not all(
            isinstance(entry.get(key), str) and entry[key].strip()
            for key in ("authority", "mechanism", "owner", "validation")
        ):
            raise ValueError("dependency lifecycle ownership evidence incomplete")
    selector = java.get("provenance", {}).get("selector_file")
    if selector != ".java-version" or java.get("source") != selector:
        raise ValueError("Java lifecycle must use the native tracked version file")
    with open(os.path.join(root, selector), encoding="utf-8") as handle:
        if not re.fullmatch(r"[1-9][0-9]*\n?", handle.read()):
            raise ValueError("Java lifecycle selector file must contain one literal major")
    label = arm.get("provenance", {}).get("label")
    if not isinstance(label, str) or not re.fullmatch(r"ubuntu-\d{2}[.]\d{2}-arm", label):
        raise ValueError("ARM64 lifecycle selector must be an explicit hosted label")

    observed_java, observed_arm = {selector}, set()
    workflow_dir = os.path.join(root, ".github", "workflows")
    for name in sorted(os.listdir(workflow_dir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = ".github/workflows/" + name
        with open(os.path.join(root, path), encoding="utf-8") as handle:
            text = handle.read()
        checked_java = 0
        for job in read_jobs(text).values():
            checkout = None
            maintenance_checkout = None
            for step in re.split(r"(?m)^      - ", job)[1:]:
                action = re.search(r"(?m)^(?:        )?uses: (actions/[^@\s]+)@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?$", step)
                if not action:
                    continue
                if action[1] == "actions/checkout":
                    destination = re.findall(r"(?m)^          path: ([^\s#]+)$", step)
                    checkout = destination[0] if len(destination) == 1 else "." if not destination else None
                    if re.findall(r"(?m)^          ref: (.+)$", step) == ["${{ github.workflow_sha }}"]:
                        if maintenance_checkout is not None:
                            raise ValueError(f"{path}: ambiguous maintenance source checkout")
                        maintenance_checkout = checkout
                elif action[1] == "actions/setup-java":
                    checked_java += 1
                    checkout = maintenance_checkout if maintenance_checkout is not None else checkout
                    if checkout is None or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", checkout) or ".." in checkout.split("/"):
                        raise ValueError(f"{path}: unsupported checkout destination")
                    expected = os.path.normpath(os.path.join(checkout, selector))
                    files = re.findall(r"(?m)^          java-version-file: ([^\s#]+)$", step)
                    if (files != [expected]
                            or re.search(r"(?m)^          java-version:", step)
                            or re.findall(r"(?m)^          check-latest: (.+)$", step) != ["true"]):
                        raise ValueError(f"{path}: Java lifecycle file/patch policy drift")
                    observed_java.add(path)
        if checked_java != text.count("actions/setup-java@"):
            raise ValueError(f"{path}: unsupported Java lifecycle declaration")
        arm_labels = re.findall(r"(?m)^    runs-on: (ubuntu-\d{2}[.]\d{2}-arm)[ \t]*$", text)
        if len(arm_labels) != len(re.findall(r"ubuntu-\d{2}[.]\d{2}-arm\b", text)) or any(v != label for v in arm_labels):
            raise ValueError(f"{path}: ARM64 lifecycle label drift or unsupported declaration")
        if arm_labels:
            observed_arm.add(path)
    for entry, observed, kind in ((java, observed_java, "Java"), (arm, observed_arm, "ARM64")):
        paths = entry.get("source_paths")
        if (not isinstance(paths, list) or len(paths) != len(set(paths))
                or set(paths) != observed or entry.get("source") not in observed):
            raise ValueError(f"{kind} lifecycle ownership scope differs from actual workflows")

    adapter = os.path.join(root, ".github", "actionlint.yaml")
    if os.path.isfile(adapter):
        with open(adapter, encoding="utf-8") as handle:
            active = "\n".join(line for line in handle if not line.lstrip().startswith("#"))
        labels = re.findall(r"(?m)^\s*-\s+(ubuntu-\d{2}[.]\d{2}-arm)\s*$", active)
        if labels and labels != [label]:
            raise ValueError("actionlint ARM64 compatibility adapter differs from reviewed label")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = parser.parse_args()
    policy_path = os.path.join(args.root, ".github", "merge-gate-policy.json")
    try:
        with open(policy_path, encoding="utf-8") as handle:
            policy = json.load(handle)
        if not policy.get("required"):
            raise ValueError("policy declares no required contexts")
        check_entries(args.root, policy["required"], "required")
        check_entries(args.root, policy.get("staged", []), "staged")
        check_workflow_security(args.root)
        check_qodana_config_authority(args.root)
        check_native_gradle_validation(args.root)
        check_dependency_lifecycle(args.root)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        return fail(str(error))
    print(
        f"workflow policy OK: {len(policy['required'])} required + "
        f"{len(policy.get('staged', []))} staged context(s)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
