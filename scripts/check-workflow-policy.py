#!/usr/bin/env python3
"""Fail-closed checks for erdMaid's required and staged workflow contexts."""

import argparse
import hashlib
import json
import os
import re
import sys

SHA = re.compile(r"@[0-9a-f]{40}(?:\s+#.*)?$")
JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$", re.MULTILINE)
EPHEMERAL_WORKFLOW = re.compile(r"^(?:research|temporary|tmp|experiment)-.*\.(?:yml|yaml)$", re.IGNORECASE)

RELEASE_QODANA_IF = (
    "${{ !cancelled() && needs.codeql_preflight.result == 'success'"
    " && needs.java-lts.result == 'success' }}"
)
RELEASE_PUBLISH_IF = (
    "${{ !cancelled() && needs.codeql_preflight.result == 'success'"
    " && needs.qodana_preflight.result == 'success'"
    " && needs.java-lts.result == 'success' }}"
)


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
        job_name = name.group(1).strip("\"'") if name else None
        if not name or (
            job_name != entry["context"]
            and not (
                entry["context"] == "Merge Gate"
                and job_name == "${{ github.event.action == 'labeled' && github.event.label.name != 'run-full-e2e' && 'Unrelated label' || 'Merge Gate' }}"
            )
        ):
            observed = name.group(1).strip() if name else "<missing>"
            raise ValueError(f"{entry['context']!r} does not match job name {observed!r}")
        if re.search(r"^    continue-on-error:", job, re.MULTILINE):
            raise ValueError(f"{entry['context']!r} can be greened by job policy")

        job_if = re.search(r"^    if:\s*(.+?)\s*$", job, re.MULTILINE)
        job_if_value = job_if.group(1).strip() if job_if else None
        if entry["context"] == "Merge Gate":
            valid_pairs = {
                ("Merge Gate", "${{ always() }}"),
                ("Merge Gate", "always()"),
                (
                    "${{ github.event.action == 'labeled' && github.event.label.name != 'run-full-e2e' && 'Unrelated label' || 'Merge Gate' }}",
                    "${{ always() && (github.event.action != 'labeled' || github.event.label.name == 'run-full-e2e') }}",
                ),
            }
            if (job_name, job_if_value) not in valid_pairs:
                raise ValueError("Merge Gate must use exact always() so failed dependencies cannot skip the gate")
            needs = re.search(r"^    needs:\s*\[([^]]+)\]\s*$", job, re.MULTILINE)
            if needs is None:
                raise ValueError("Merge Gate must declare an inline needs list")
            observed_needs = {item.strip() for item in needs.group(1).split(",") if item.strip()}
            expected_needs = {
                "scope", "build", "test", "verify", "staticAnalysis",
                "dependencySubmissionValidation", "dependencyReview",
                "hostApiEvidence", "starterE2E",
            }
            if observed_needs != expected_needs:
                raise ValueError(
                    f"Merge Gate expected needs={sorted(expected_needs)!r}, got {sorted(observed_needs)!r}"
                )
            if "DEPENDENCY_SUBMISSION_VALIDATION_RESULT: ${{ needs.dependencySubmissionValidation.result }}" not in job:
                raise ValueError("Merge Gate must expose dependencySubmissionValidation result")
            if (
                '"Dependency submission PR validation=$DEPENDENCY_SUBMISSION_VALIDATION_RESULT"' not in job
                and 'require_conditional "Dependency submission PR validation" "$pr_only_required" "$DEPENDENCY_SUBMISSION_VALIDATION_RESULT"' not in job
            ):
                raise ValueError("Merge Gate must aggregate dependencySubmissionValidation result")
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
                if ref.startswith("./") or ref in LOCAL_LTS_CALLS:
                    continue
                if not SHA.search(ref):
                    raise ValueError(f"{os.path.basename(path)} contains mutable action ref {ref!r}")
        jobs = read_jobs(text)
        for job_id, job in jobs.items():
            reusable_call = re.search(r"^    uses:\s*(?:\./|\$/)", job, re.MULTILINE) is not None
            if not reusable_call and not re.search(r"^    timeout-minutes:\s*[1-9][0-9]*\s*$", job, re.MULTILINE):
                raise ValueError(f"{os.path.basename(path)}:{job_id} has no timeout-minutes")
        if os.path.basename(path) != "java-lts.yml" and not re.search(r"^concurrency:\s*$", text, re.MULTILINE):
            raise ValueError(f"{os.path.basename(path)} has no concurrency control")

def reviewed_qodana_scan_scope(config):
    """Accept the reviewed inspection scope, without product exemptions.

    This is a bounded check of our maintained plain-key config format, not a YAML parser.
    """
    sections = {}
    current = None
    for line in config.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            match = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*)", line)
            if not match or match[1] in sections:
                raise ValueError("Qodana config requires unique plain top-level keys")
            current = match[1]
            sections[current] = [match[2]]
        elif current is None:
            raise ValueError("Qodana config has no parent key")
        else:
            sections[current].append(line)
    reviewed_keys = {"version", "linter", "projectJDK", "profile", "failureConditions", "exclude"}
    if set(sections) - reviewed_keys:
        raise ValueError("Qodana config has unreviewed top-level options affecting scan scope")
    if sections.get("profile") != ["", "  name: qodana.recommended"]:
        raise ValueError("Qodana config must use the reviewed inspection profile without overrides")
    generated_only = ["", "  - name: All", "    paths:", "      - .qodana"]
    if "exclude" in sections and sections["exclude"] != generated_only:
        raise ValueError("Qodana config may exclude only its generated analysis workspace")
    return "qodana.recommended"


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
    reviewed_qodana_scan_scope(config)
    for name in ("build.yml", "qodana-full.yml", "qodana-scan.yml"):
        with open(os.path.join(root, ".github", "workflows", name), encoding="utf-8") as handle:
            workflow = handle.read()
        # Also reject overrides in folded or multiline args, not just inline.
        active_lines = "\n".join(
            line for line in workflow.splitlines() if not line.lstrip().startswith("#")
        )
        if re.search(r"(?:^|[\s,])--(?:image|linter)(?:[\s,=]|$)", active_lines):
            raise ValueError(f"{name} duplicates Qodana linter authority")


def release_named_steps(job):
    """Return active named steps under the repository's canonical block layout."""
    return re.split(r"(?m)^      - ", job)[1:]


def release_named_step(job, name):
    matches = [step for step in release_named_steps(job)
               if step.splitlines() and step.splitlines()[0] == f"name: {name}"]
    if len(matches) != 1:
        raise ValueError("required Marketplace release step missing or duplicated")
    return matches[0]


def release_block_mapping(text, field, indentation):
    """Accept only a simple active block mapping at the exact field indentation.

    These release contracts deliberately use canonical scalar expressions. A
    comment, duplicate key, flow mapping, tag, anchor, merge or malformed value
    cannot satisfy the expected active assignment. Full YAML syntax is checked
    independently by actionlint.
    """
    lines = text.splitlines()
    header = re.compile(rf"^{' ' * indentation}{re.escape(field)}[ \t]*:[ \t]*(.*)$")
    matches = [(i, header.fullmatch(line).group(1)) for i, line in enumerate(lines)
               if header.fullmatch(line)]
    if (len(matches) != 1 or matches[0][1]
            or lines[matches[0][0]] != " " * indentation + field + ":"):
        raise ValueError("required Marketplace release mapping missing or malformed")
    result = {}
    entry = re.compile(rf"^{' ' * (indentation + 2)}([A-Za-z0-9_-]+):[ \t]+([^ \t].*)$")
    for line in lines[matches[0][0] + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if len(line) - len(line.lstrip(" ")) <= indentation:
            break
        match = entry.fullmatch(line)
        if not match or match[1] in result:
            raise ValueError("required Marketplace release mapping malformed or duplicated")
        result[match[1]] = match[2]
    if not result:
        raise ValueError("required Marketplace release mapping empty")
    return result


def release_shell_lines(step):
    """Read actual literal shell lines, not tokens elsewhere in a job."""
    lines = step.splitlines()
    headers = [i for i, line in enumerate(lines) if line == "        run: |"]
    if len(headers) != 1:
        raise ValueError("required Marketplace release shell missing or malformed")
    result = []
    for line in lines[headers[0] + 1:]:
        if not line.strip():
            continue
        if len(line) - len(line.lstrip(" ")) <= 8:
            break
        result.append(line.strip())
    return result


def release_single_line_scalar(text, field, indentation):
    """Read one canonical plain scalar; reject active continuation lines.

    This is a narrow contract for reviewed one-line release fields, not a
    general YAML parser. The repository's actionlint checks YAML semantics.
    """
    lines = text.splitlines()
    pattern = re.compile(rf"^{' ' * indentation}{re.escape(field)}:[ \t]+([^ \t].*)$")
    hits = [(index, pattern.fullmatch(line).group(1))
            for index, line in enumerate(lines) if pattern.fullmatch(line)]
    if len(hits) != 1:
        return None
    index, value = hits[0]
    for line in lines[index + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if len(line) - len(line.lstrip(" ")) > indentation:
            return None
        break
    return value


def release_direct_needs(job):
    """Parse the canonical scalar/inline list, rejecting duplicate dependencies."""
    scalar = release_single_line_scalar(job, "needs", 4)
    if scalar is None:
        return set()
    value = scalar.strip()
    names = [part.strip() for part in value[1:-1].split(",")] if (
        value.startswith("[") and value.endswith("]")) else [value]
    if (not all(re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in names)
            or len(names) != len(set(names))):
        return set()
    return set(names)


def release_active_fields(text, indentation):
    fields = []
    for line in text.splitlines():
        if (not line.strip() or line.lstrip().startswith("#")
                or len(line) - len(line.lstrip(" ")) != indentation):
            continue
        match = re.fullmatch(rf"^{' ' * indentation}([A-Za-z0-9_-]+):.*$", line)
        if not match or match[1] in fields:
            return set()
        fields.append(match[1])
    return set(fields)


def release_step_unconditional(step, *, has_id=False):
    expected = {"env", "shell", "run"} | ({"id"} if has_id else set())
    return (release_active_fields(step, 8) == expected
            and release_single_line_scalar(step, "shell", 8) == "bash")


PUBLISH_REQUIRED = "${{ steps.state.outputs.publish == 'true' }}"
PUBLISH_APPROVAL = (
    "${{ steps.state.outputs.publish == 'true' && github.event_name == 'workflow_dispatch'"
    " && inputs.use_v111_local_codeql }}"
)


def publisher_step(name, condition=None, *, identity=None, action=None, shell=False, env=True):
    """Describe the reviewed control fields of one named publisher step."""
    fields = {"uses", "with"} if action else {"run"} | ({"env"} if env else set())
    if condition is not None:
        fields.add("if")
    if identity is not None:
        fields.add("id")
    if shell:
        fields.add("shell")
    return (f"name: {name}", frozenset(fields), condition, identity, action)


# Exact order, guard class, step kind and output binding for the reviewed
# publisher. Changes to this control structure require an explicit review.
# The specialized terminal/receipt checks below remain authoritative for
# command semantics, and actionlint validates the entire workflow syntax.
MARKETPLACE_PUBLISHER_STEPS = (
    publisher_step("Fetch immutable release source", action="actions/checkout"),
    publisher_step("Prove release identity and reviewed-main ancestry", identity="source", shell=True),
    publisher_step("Resolve publication recovery state", identity="state", shell=True),
    publisher_step("Setup Java", PUBLISH_REQUIRED, action="actions/setup-java"),
    publisher_step("Setup Gradle", PUBLISH_REQUIRED, action="gradle/actions/setup-gradle"),
    publisher_step("Build and verify exact Marketplace candidate", PUBLISH_REQUIRED, shell=True),
    publisher_step("Verify publication credentials", PUBLISH_REQUIRED, shell=True),
    publisher_step("Sign exact Marketplace artifact", PUBLISH_REQUIRED),
    publisher_step("Verify signed Marketplace artifact", PUBLISH_REQUIRED),
    publisher_step("Capture verified signed artifact", PUBLISH_REQUIRED, identity="signed", shell=True),
    publisher_step("Attest verified signed artifact", PUBLISH_REQUIRED, action="actions/attest"),
    publisher_step("Verify current v1.1.1 owner approval before publication", PUBLISH_APPROVAL),
    publisher_step("Lock publication identity", PUBLISH_REQUIRED, shell=True),
    publisher_step("Re-verify current v1.1.1 owner approval immediately before publication", PUBLISH_APPROVAL),
    publisher_step("Publish verified artifact to JetBrains Marketplace", PUBLISH_REQUIRED),
    publisher_step("Recheck signed artifact identity", PUBLISH_REQUIRED, shell=True),
    publisher_step("Upload verified signed GitHub Release asset", PUBLISH_REQUIRED),
    publisher_step("Mark publication complete", PUBLISH_REQUIRED, identity="publication-complete", shell=True),
    publisher_step("Record verified publication disposition", identity="terminal", shell=True),
)


def check_publisher_step_contract(publisher, contract):
    """Require the reviewed ordered control contract for every publisher step."""
    diagnostic = "required Marketplace publisher fatal-step policy missing"
    _, found, body = publisher.partition("\n    steps:\n")
    if not found:
        raise ValueError(diagnostic)
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indentation = len(line) - len(line.lstrip(" "))
        if indentation <= 6 and not re.fullmatch(r"      - name: .+", line):
            raise ValueError(diagnostic)
    steps = release_named_steps(body)
    if not steps or len(steps) != len(contract):
        raise ValueError(diagnostic)
    for index, (name, fields, condition, identity, action) in enumerate(contract):
        step = steps[index]
        if (step.splitlines()[0] != name
                or release_active_fields(step, 8) != fields
                or release_single_line_scalar(step, "if", 8) != condition
                or release_single_line_scalar(step, "id", 8) != identity):
            raise ValueError(diagnostic)
        if action is not None:
            uses = release_single_line_scalar(step, "uses", 8) or ""
            if not re.fullmatch(rf"{re.escape(action)}@[0-9a-f]{{40}}(?:[ \t]+#.*)?", uses):
                raise ValueError(diagnostic)
        elif "shell" in fields:
            if (release_single_line_scalar(step, "shell", 8) != "bash"
                    or not release_shell_lines(step)):
                raise ValueError(diagnostic)
        elif not release_single_line_scalar(step, "run", 8):
            raise ValueError(diagnostic)


def check_marketplace_publisher_step_policy(publisher):
    check_publisher_step_contract(publisher, MARKETPLACE_PUBLISHER_STEPS)


def check_marketplace_publication_receipt(publisher):
    """The disposition must follow the reviewed publication and evidence writes.

    Validate active named steps and commands rather than accepting a successful
    but empty completion step. This is a static contract; hosted publication and
    Marketplace readback are separate evidence.
    """
    try:
        lock = release_named_step(publisher, "Lock publication identity")
        approval = release_named_step(publisher, "Re-verify current v1.1.1 owner approval immediately before publication")
        publish = release_named_step(publisher, "Publish verified artifact to JetBrains Marketplace")
        recheck = release_named_step(publisher, "Recheck signed artifact identity")
        asset = release_named_step(publisher, "Upload verified signed GitHub Release asset")
        complete = release_named_step(publisher, "Mark publication complete")
        disposition = release_named_step(publisher, "Record verified publication disposition")
        lock_shell = release_shell_lines(lock)
        recheck_shell = release_shell_lines(recheck)
        complete_shell = release_shell_lines(complete)
        lock_env = release_block_mapping(lock, "env", 8)
        approval_env = release_block_mapping(approval, "env", 8)
        publish_env = release_block_mapping(publish, "env", 8)
        recheck_env = release_block_mapping(recheck, "env", 8)
        asset_env = release_block_mapping(asset, "env", 8)
        complete_env = release_block_mapping(complete, "env", 8)
    except ValueError as error:
        raise ValueError("required Marketplace publication receipt contract missing") from error
    publication_condition = "${{ steps.state.outputs.publish == 'true' }}"
    # A completion receipt is meaningful only when the actual publish and
    # signed-asset upload are required in the same ordered publication branch.
    steps = release_named_steps(publisher)
    sequence = [lock, approval, publish, recheck, asset, complete, disposition]
    # The reviewed receipt sequence is contiguous, including the existing
    # exception-only approval recheck. Do not accept intervening steps.
    if (steps[-len(sequence):] != sequence
            or any(release_single_line_scalar(step, "if", 8) != publication_condition
                   for step in (lock, publish, recheck, asset, complete))
            or release_single_line_scalar(approval, "if", 8) != (
                "${{ steps.state.outputs.publish == 'true' && github.event_name == 'workflow_dispatch'"
                " && inputs.use_v111_local_codeql }}")
            or any(re.search(r"(?m)^        continue-on-error:", step) for step in sequence)
            or release_active_fields(lock, 8) != {"if", "env", "shell", "run"}
            or release_active_fields(approval, 8) != {"if", "env", "run"}
            or release_active_fields(publish, 8) != {"if", "env", "run"}
            or release_active_fields(recheck, 8) != {"if", "env", "shell", "run"}
            or release_active_fields(asset, 8) != {"if", "env", "run"}
            or release_active_fields(complete, 8) != {"id", "if", "env", "shell", "run"}
            or any(release_single_line_scalar(step, "shell", 8) != "bash"
                   for step in (lock, recheck, complete))):
        raise ValueError("required Marketplace publication receipt contract missing")
    token = {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}
    if (lock_env != {
            **token,
            "RELEASE_VERSION": "${{ steps.source.outputs.version }}",
            "RELEASE_COMMIT": "${{ steps.source.outputs.commit }}",
            "RELEASE_ARTIFACT": "${{ steps.signed.outputs.name }}",
            "RELEASE_SHA256": "${{ steps.signed.outputs.sha256 }}",
        }
            or approval_env != {"GH_TOKEN": "${{ github.token }}"}
            or publish_env != {
                "RELEASE_VERSION": "${{ steps.source.outputs.version }}",
                "PUBLISH_TOKEN": "${{ secrets.PUBLISH_TOKEN }}",
                "CERTIFICATE_CHAIN": "${{ secrets.CERTIFICATE_CHAIN }}",
                "PRIVATE_KEY": "${{ secrets.PRIVATE_KEY }}",
                "PRIVATE_KEY_PASSWORD": "${{ secrets.PRIVATE_KEY_PASSWORD }}",
            }
            or recheck_env != {
                "RELEASE_ARTIFACT": "${{ steps.signed.outputs.path }}",
                "EXPECTED_SHA256": "${{ steps.signed.outputs.sha256 }}",
            }
            or asset_env != {**token, "RELEASE_ARTIFACT": "${{ steps.signed.outputs.path }}"}
            or complete_env != token):
        raise ValueError("required Marketplace publication receipt binding missing")
    # The lock must construct the complete identity consumed by recovery,
    # including the exact source and signed digest, before its upload. Compare
    # reviewed active lines; horizontal formatting of the jq args is immaterial.
    expected_lock_shell = [
        "set -euo pipefail",
        'jq -n --arg tag "$RELEASE_TAG" --arg version "$RELEASE_VERSION"'
        ' --arg commit "$RELEASE_COMMIT" --arg artifact "$RELEASE_ARTIFACT"'
        ' --arg sha "$RELEASE_SHA256" ' + "'{",
        "schema: 1,",
        'publication_state: "pending",',
        "tag: $tag,",
        "version: $version,",
        "commit: $commit,",
        "artifact: $artifact,",
        "artifact_sha256: $sha,",
        'marketplace_channel: "default",',
        "author_signed: true",
        "}' > " + '"$RUNNER_TEMP/erdmaid-release-identity.json"',
        'gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-identity.json"',
    ]
    normalized_lock = [re.sub(r"[ \t]+", " ", line) for line in lock_shell]
    if (normalized_lock != expected_lock_shell
            or release_single_line_scalar(approval, "run", 8) != (
                'python3 "$RUNNER_TEMP/release_codeql_erdmaid_111.py" check-publication-approval'
                ' "$RUNNER_TEMP/v111-approval.json"')
            or release_single_line_scalar(publish, "run", 8)
                != './gradlew publishPlugin -x signPlugin -PbuildVersion="$RELEASE_VERSION"'
            or recheck_shell != [
                "set -euo pipefail",
                'actual="$(sha256sum "$RELEASE_ARTIFACT" | awk \'{print $1}\')"',
                '[ "$actual" = "$EXPECTED_SHA256" ]',
            ]
            or release_single_line_scalar(asset, "run", 8)
                != 'gh release upload "$RELEASE_TAG" "$RELEASE_ARTIFACT"'
            or len(complete_shell) != 3 or complete_shell[0] != "set -euo pipefail"
            or not re.fullmatch(
                r'jq \'[.]publication_state = "published"\'[ \t]+'
                r'"\$RUNNER_TEMP/erdmaid-release-identity[.]json"[ \t]+>[ \t]+'
                r'"\$RUNNER_TEMP/erdmaid-release-published[.]json"',
                complete_shell[1])
            or complete_shell[2] != 'gh release upload "$RELEASE_TAG" "$RUNNER_TEMP/erdmaid-release-published.json"'):
        raise ValueError("required Marketplace publication receipt command missing")


def check_qodana_release_boundary(root):
    workflows = os.path.join(root, ".github", "workflows")
    def read(name):
        with open(os.path.join(workflows, name), encoding="utf-8") as handle:
            return handle.read()
    scan = read("qodana-scan.yml")
    job = read_jobs(scan).get("full-scan", "")
    if (not re.search(
            r"(?m)^      - name: Qodana - Full Code Inspection\n"
            r"        env:\n"
            r"          QODANA_REVISION: \$\{\{ inputs\.candidate_sha \}\}\n"
            r"        uses: JetBrains/qodana-action@[0-9a-f]{40} # v[^\s]+$",
            job,
        )
            or "pr-mode: false" not in job
            or ".github/scripts/check-qodana-sarif.py" not in job
            or "Bind successful scan to caller source" not in job
            or "candidate_sha: ${{ steps.verified.outputs.candidate_sha }}" not in job
            or re.search(r"(?m)^\s*continue-on-error:", job)):
        raise ValueError("required Qodana scanner contract missing")
    for name, consumer, required_needs, source in (
        ("release.yml", "publish", {"codeql_preflight", "qodana_preflight", "java-lts"},
         "${{ needs.codeql_preflight.outputs.candidate_sha }}"),
        ("marketplace-candidate.yml", "candidate", {"java-lts", "qodana_preflight"},
         "${{ github.sha }}"),
    ):
        jobs = read_jobs(read(name))
        prerequisite = jobs.get("qodana_preflight", "")
        downstream = jobs.get(consumer, "")
        if name == "release.yml":
            # Only reviewed explicit conjunctions may replace implicit success().
            # They reject every failed/skipped/cancelled mandatory prerequisite while
            # allowing the intentionally skipped transitive local-proof job.
            expected_qodana_if = (RELEASE_QODANA_IF,)
            expected_publish_if = (RELEASE_PUBLISH_IF,)
            qodana_dependencies_ok = release_direct_needs(prerequisite) == {"codeql_preflight", "java-lts"}
            downstream_needs = release_direct_needs(downstream)
        else:
            expected_qodana_if = expected_publish_if = ()
            qodana_dependencies_ok = True
            downstream_needs = direct_needs(downstream)
        def job_conditions(job_text):
            return tuple(re.findall(r"(?m)^    if:[ \t]*(.*)$", job_text))
        if ("uses: $/.github/workflows/qodana-scan.yml" not in prerequisite
                or "candidate_sha: " + source not in prerequisite
                or not qodana_dependencies_ok
                or (name == "release.yml" and (
                    release_single_line_scalar(prerequisite, "if", 4) != RELEASE_QODANA_IF
                    or release_single_line_scalar(downstream, "if", 4) != RELEASE_PUBLISH_IF))
                or job_conditions(prerequisite) != expected_qodana_if
                or re.search(r"(?m)^    continue-on-error:", prerequisite)
                or downstream_needs != required_needs
                or job_conditions(downstream) != expected_publish_if
                or re.search(r"(?m)^    continue-on-error:", downstream)
                or "QODANA_SOURCE_SHA: ${{ needs.qodana_preflight.outputs.candidate_sha }}" not in downstream
                or ('test "$tag_sha" = "$QODANA_SOURCE_SHA"' if name == "release.yml"
                    else '"$ACTUAL_SHA" != "$QODANA_SOURCE_SHA"') not in downstream):
            raise ValueError(f"{name}: required Qodana release preflight or source binding missing")
    release_text = read("release.yml")
    release = read_jobs(release_text)
    preflight = release.get("codeql_preflight", "")
    publisher = release.get("publish", "")
    # The reviewed one-line publication commands use the runner's standard
    # execution defaults. A new workflow/publisher defaults mapping, including
    # a shell or working-directory override, requires review of that contract.
    workflow_fields = release_active_fields(release_text, 0)
    publisher_fields = release_active_fields(publisher, 4)
    if (not workflow_fields or not publisher_fields
            or "defaults" in workflow_fields or "defaults" in publisher_fields):
        raise ValueError("required Marketplace publication inherited defaults contract missing")
    gate = release.get("release_gate", "")
    gate_header = gate.split("\n    steps:", 1)[0]
    # Fail closed if the optional state contract or nonprivileged terminal gate
    # vanishes. Bind each direct job's real result and the publisher's final output.
    expected_gate_needs = {"codeql_v111_local_proof", "codeql_preflight",
                           "qodana_preflight", "java-lts", "publish"}
    optional_bindings = {
        "LOCAL_PROOF_REQUESTED": "${{ github.event_name == 'workflow_dispatch' && inputs.use_v111_local_codeql }}",
        "LOCAL_PROOF_RESULT": "${{ needs.codeql_v111_local_proof.result }}",
    }
    expected_gate_inputs = {
        **optional_bindings,
        "CODEQL_RESULT": "${{ needs.codeql_preflight.result }}",
        "QODANA_RESULT": "${{ needs.qodana_preflight.result }}",
        "JAVA_LTS_RESULT": "${{ needs.java-lts.result }}",
        "PUBLISH_RESULT": "${{ needs.publish.result }}",
        "DISPOSITION": "${{ needs.publish.outputs.disposition }}",
    }
    try:
        optional_step = release_named_step(preflight, "Require expected optional CodeQL proof state")
        terminal_gate_step = release_named_step(gate, "Require successful release prerequisites and verified publication")
        terminal_publish_step = release_named_step(publisher, "Record verified publication disposition")
        source_step = release_named_step(publisher, "Prove release identity and reviewed-main ancestry")
        complete_step = release_named_step(publisher, "Mark publication complete")
        optional_env = release_block_mapping(optional_step, "env", 8)
        gate_env = release_block_mapping(terminal_gate_step, "env", 8)
        publisher_env = release_block_mapping(terminal_publish_step, "env", 8)
        source_env = release_block_mapping(source_step, "env", 8)
        publisher_outputs = release_block_mapping(publisher, "outputs", 4)
        preflight_outputs = release_block_mapping(preflight, "outputs", 4)
        qodana_inputs = release_block_mapping(release.get("qodana_preflight", ""), "with", 4)
        optional_shell = release_shell_lines(optional_step)
        gate_shell = release_shell_lines(terminal_gate_step)
        publish_shell = release_shell_lines(terminal_publish_step)
    except ValueError as error:
        raise ValueError("required Marketplace active binding or terminal release gate missing") from error

    # These three small, reviewed shell bodies are canonical, ordered contracts.
    # Keep the complete selectors, arms, failure paths and command boundaries;
    # semantic alternatives require review alongside the behavioral fixtures.
    optional_shell_contract = [
        'set -euo pipefail',
        'case "$LOCAL_PROOF_REQUESTED:$LOCAL_PROOF_RESULT" in',
        'false:skipped|true:success) ;;',
        '*) echo "::error::Unexpected optional CodeQL proof result."; exit 1 ;;',
        'esac',
    ]
    gate_shell_contract = optional_shell_contract + [
        '[ "$CODEQL_RESULT" = success ] &&',
        '[ "$QODANA_RESULT" = success ] &&',
        '[ "$JAVA_LTS_RESULT" = success ] &&',
        '[ "$PUBLISH_RESULT" = success ] || {',
        'echo "::error::Required Marketplace release job did not succeed."',
        'exit 1',
        '}',
        'case "$DISPOSITION" in',
        'published|verified-existing) ;;',
        '*) echo "::error::Marketplace release lacks verified publication disposition."; exit 1 ;;',
        'esac',
    ]
    publish_shell_contract = [
        'set -euo pipefail',
        'case "$PUBLISH_REQUIRED:$COMPLETE_OUTCOME" in',
        'true:success) echo "disposition=published" >> "$GITHUB_OUTPUT" ;;',
        'false:skipped) echo "disposition=verified-existing" >> "$GITHUB_OUTPUT" ;;',
        '*) echo "::error::Publication did not reach a verified terminal state."; exit 1 ;;',
        'esac',
    ]
    if (optional_env != optional_bindings or not release_step_unconditional(optional_step)
            or release_named_steps(preflight)[0] != optional_step
            or optional_shell != optional_shell_contract):
        raise ValueError("required Marketplace optional proof-state contract missing")
    if gate_env != expected_gate_inputs:
        raise ValueError("required Marketplace active terminal gate binding missing")
    if (publisher_env != {
                "PUBLISH_REQUIRED": "${{ steps.state.outputs.publish }}",
                "COMPLETE_OUTCOME": "${{ steps.publication-complete.outcome }}",
            }
            or publisher_outputs != {"disposition": "${{ steps.terminal.outputs.disposition }}"}
            or preflight_outputs != {"candidate_sha": "${{ steps.candidate.outputs.sha }}"}
            or qodana_inputs != {
                "java_lts": "${{ needs.java-lts.outputs.major }}",
                "candidate_sha": "${{ needs.codeql_preflight.outputs.candidate_sha }}",
            }
            or source_env.get("CODEQL_SOURCE_SHA") != "${{ needs.codeql_preflight.outputs.candidate_sha }}"
            or source_env.get("QODANA_SOURCE_SHA") != "${{ needs.qodana_preflight.outputs.candidate_sha }}"):
        raise ValueError("required Marketplace active release-source or disposition binding missing")
    if (release_direct_needs(preflight) != {"codeql_v111_local_proof"}
            or release_single_line_scalar(preflight, "if", 4) != "${{ !cancelled() }}"
            or release_direct_needs(gate) != expected_gate_needs
            or release_single_line_scalar(gate, "if", 4) != "${{ !cancelled() }}"
            or release_active_fields(gate_header, 4) != {
                "name", "needs", "if", "runs-on", "timeout-minutes", "permissions",
            }
            or release_single_line_scalar(gate_header, "permissions", 4) != "{}"
            or re.search(r"(?m)^    environment:", gate_header)
            or re.search(r"(?m)^\s*continue-on-error:", gate)
            or not release_step_unconditional(terminal_gate_step)
            or release_named_steps(gate) != [terminal_gate_step]
            or "secrets." in gate or "github.token" in gate
            or gate_shell != gate_shell_contract
            or not release_step_unconditional(terminal_publish_step, has_id=True)
            or release_named_steps(publisher)[-1] != terminal_publish_step
            or release_single_line_scalar(terminal_publish_step, "id", 8) != "terminal"
            or release_active_fields(complete_step, 8) != {"id", "if", "env", "shell", "run"}
            or release_single_line_scalar(complete_step, "id", 8) != "publication-complete"
            or release_single_line_scalar(complete_step, "if", 8) != "${{ steps.state.outputs.publish == 'true' }}"
            or re.search(r"(?m)^        continue-on-error:", complete_step)
            or publish_shell != publish_shell_contract):
        raise ValueError("required Marketplace terminal release gate missing")
    check_marketplace_publication_receipt(publisher)
    check_marketplace_publisher_step_policy(publisher)
    candidate = read_jobs(read("marketplace-candidate.yml")).get("qodana_preflight", "")
    validate_match = re.search(
        r'(?m)^      - name: Validate Marketplace candidate version\n'
        r'        if: \$\{\{ inputs\.validate_candidate_version \}\}\n'
        r'        env:\n'
        r'          RELEASE_VERSION: \$\{\{ inputs\.candidate_version \}\}\n'
        r'        shell: bash\n'
        r'        run: python3 scripts/marketplace_candidate\.py validate-version -- "\$RELEASE_VERSION"$',
        job,
    )
    scan_match = re.search(r'(?m)^      - name: Qodana - Full Code Inspection$', job)
    if ("validate_candidate_version: true" not in candidate
            or "candidate_version: ${{ inputs.version }}" not in candidate
            or not validate_match
            or not scan_match
            or validate_match.start() > scan_match.start()):
        raise ValueError("Marketplace candidate must validate version before full Qodana")
    if "uses: JetBrains/qodana-action@" in read("build.yml"):
        raise ValueError("routine PR Qodana inspection restored")
    if "uses: $/.github/workflows/qodana-scan.yml" not in read("qodana-full.yml"):
        raise ValueError("scheduled/manual Qodana must use the shared scanner")


def check_native_gradle_validation(root):
    # Review the executable workflow contract, not a second Gradle wrapper.
    expected = {
        "build.yml": ("(set -o pipefail; ./gradlew --no-daemon verifyPlugin 2>&1 | tee",),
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
        if re.search(r"(?:run:[ \t]+)?\./gradlew --no-daemon (?:check|verifyPlugin|test\b)[^\n]*\|\|", workflow):
            raise ValueError(f"{name} masks Gradle validation failure")


def check_full_qualification_intent(root):
    """Bind the pre-open full branch intent to data, never shell interpolation."""
    with open(os.path.join(root, ".github/workflows/build.yml"), encoding="utf-8") as handle:
        jobs = read_jobs(handle.read())
    step = release_named_step(jobs.get("scope", ""), "Select validation scope")
    binding = {
        "EVENT_NAME": "${{ github.event_name }}",
        "BASE_SHA": "${{ github.event.pull_request.base.sha }}",
        "HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
        "HEAD_REF": "${{ github.event.pull_request.head.ref }}",
        "IN_REPO_HEAD": "${{ github.event.pull_request.head.repo.full_name == github.repository }}",
        "MERGE_SHA": "${{ github.sha }}",
        "CHECKOUT_OUTCOME": "${{ steps.scope-checkout.outcome }}",
        "IS_DRAFT": "${{ github.event.pull_request.draft }}",
        "REQUEST_FULL": "${{ contains(github.event.pull_request.labels.*.name, 'run-full-e2e') }}",
    }
    lines = release_shell_lines(step)
    selector = 'elif [[ "${REQUEST_FULL:-false}" == true || ( "${IN_REPO_HEAD:-false}" == true && "${HEAD_REF:-}" == ci/full-e2e/?* ) ]]; then'
    draft = 'if [ "${EVENT_NAME:-pull_request}" = "pull_request" ] && [ "${IS_DRAFT:-false}" = true ]; then'
    if (release_active_fields(step, 8) != {"id", "env", "shell", "run"}
            or release_single_line_scalar(step, "id", 8) != "scope"
            or release_single_line_scalar(step, "shell", 8) != "bash"
            or release_block_mapping(step, "env", 8) != binding
            or lines.count(selector) != 1
            or lines.count(draft) != 1
            or lines.index(selector) >= lines.index(draft)
            or any("${{" in line for line in lines)):
        raise ValueError("full qualification intent binding differs")
    # Predeclared full branches must not cause the metadata workflow to create
    # another full-label event. The existing path labels remain independent.
    for path in (".github/labeler.yml", ".github/workflows/pr-metadata.yml"):
        with open(os.path.join(root, path), encoding="utf-8") as handle:
            if any("run-full-e2e" in line for line in handle if not line.lstrip().startswith("#")):
                raise ValueError("full qualification intent must not be applied by metadata automation")


def check_idea_host_colocation(root):
    """Bind the full-route IDEA receipt to the sole native Test invocation."""
    with open(os.path.join(root, ".github/workflows/build.yml"), encoding="utf-8") as handle:
        jobs = read_jobs(handle.read())
    with open(os.path.join(root, ".github/workflows/host-api-evidence.yml"), encoding="utf-8") as handle:
        host_workflow = handle.read()
    test = jobs.get("test", "")
    gate = jobs.get("mergeGate", "")
    full = "${{ needs.scope.outputs.docs_only == 'false' && needs.scope.outputs.host_api_evidence == 'true' }}"
    fast = "${{ needs.scope.outputs.docs_only != 'true' && needs.scope.outputs.host_api_evidence == 'false' }}"
    upload_guard = "${{ always() && needs.scope.outputs.docs_only == 'false' && needs.scope.outputs.host_api_evidence == 'true' }}"
    names = []
    receipt_env = {
        "CONTROLS_OUTCOME": "${{ steps.idea-host-controls.outcome }}",
        "CLEANUP_OUTCOME": "${{ steps.idea-host-clean.outcome }}",
        "TEST_OUTCOME": "${{ steps.full-tests.outcome }}",
        "INVENTORY_OUTCOME": "${{ steps.idea-host-inventory.outcome }}",
        "UPLOAD_OUTCOME": "${{ steps.idea-host-upload.outcome }}",
        "ARTIFACT_ID": "${{ steps.idea-host-upload.outputs.artifact-id }}",
    }

    def require_step(name, guard, *, identity=None, command=None, shell_lines=None,
                     shell=None, env=None, artifact=False):
        step = release_named_step(test, name)
        fields = {"if"}
        if identity is not None:
            fields.add("id")
        if command is not None or shell_lines is not None:
            fields.add("run")
        if shell is not None:
            fields.add("shell")
        if env is not None:
            fields.add("env")
        if artifact:
            fields.update({"uses", "with"})
        if (release_active_fields(step, 8) != fields
                or release_single_line_scalar(step, "if", 8) != guard
                or release_single_line_scalar(step, "id", 8) != identity
                or release_single_line_scalar(step, "shell", 8) != shell
                or (command is not None and release_single_line_scalar(step, "run", 8) != command)
                or (shell_lines is not None and release_shell_lines(step) != shell_lines)
                or (env is not None and release_block_mapping(step, "env", 8) != env)):
            raise ValueError(f"{name} guard, command or evidence binding differs")
        if artifact:
            action = release_single_line_scalar(step, "uses", 8) or ""
            if (not re.fullmatch(r"actions/upload-artifact@[0-9a-f]{40}(?: # v[^\s]+)?", action)
                    or release_block_mapping(step, "with", 8) != {
                        "name": "idea-host-api-evidence",
                        "path": "build/reports/hostApiEvidence/idea",
                        "if-no-files-found": "warn",
                    }):
                raise ValueError("IDEA host artifact contract differs")
        names.append(name)

    try:
        if (not test or not gate or set(read_jobs(host_workflow)) != {"datagrip-host-api-evidence"}
                or "./gradlew" in host_workflow or "idea-host-api-evidence" in host_workflow
                or release_block_mapping(test, "outputs", 4) != {
                    "idea_host_verified": "${{ steps.idea-host-receipt.outputs.verified }}",
                }
                or re.search(r"(?m)^    continue-on-error:", test)
                or test.count("./gradlew") != 2):
            raise ValueError("exactly one Test invocation per scope and separate DataGrip required")
        require_step("Check IDEA inventory negative controls", full, identity="idea-host-controls",
                     command="python3 scripts/test_database_host_api_inventory.py")
        require_step("Clean prior IDEA host API evidence", full, identity="idea-host-clean",
                     command="rm -rf build/reports/hostApiEvidence/idea build/test-results/test")
        require_step("Run Tests", fast, command="./gradlew --no-daemon check")
        require_step("Run full Tests with fresh IDEA host evidence", full, identity="full-tests",
                     command="./gradlew --no-daemon check test --rerun")
        require_step("Collect exact IDEA host API evidence", full, identity="idea-host-inventory",
                     shell_lines=[
                         "python3 scripts/database_host_api_inventory.py \\",
                         "--verify-idea-junit build/test-results/test/TEST-com.algorist.erdmaid.host.DatabaseHostApiPathTest.xml \\",
                         "--evidence-dir build/reports/hostApiEvidence/idea \\",
                         "--output build/reports/hostApiEvidence/idea/api-inventory.json",
                     ])
        require_step("Upload IDEA API evidence", upload_guard, identity="idea-host-upload", artifact=True)
        require_step("Confirm IDEA host API evidence", full, identity="idea-host-receipt",
                     shell="bash", env=receipt_env, shell_lines=[
                         "set -euo pipefail",
                         'for outcome in "$CONTROLS_OUTCOME" "$CLEANUP_OUTCOME" "$TEST_OUTCOME" "$INVENTORY_OUTCOME" "$UPLOAD_OUTCOME"; do',
                         'test "$outcome" = success || exit 1',
                         "done",
                         '[[ "$ARTIFACT_ID" =~ ^[1-9][0-9]*$ ]] || exit 1',
                         "for file in idea-home.txt target-evidence.txt api-inventory.json; do",
                         'test -s "build/reports/hostApiEvidence/idea/$file" || exit 1',
                         "done",
                         "echo 'verified=true' >> \"$GITHUB_OUTPUT\"",
                     ])
        observed_names = [step.splitlines()[0][6:] for step in release_named_steps(test)
                          if step.splitlines() and step.splitlines()[0].startswith("name: ")]
        if [name for name in observed_names if name in names] != names:
            raise ValueError("IDEA host proof step order differs")
        # This co-location must not remove either required DataGrip inventory.
        datagrip = read_jobs(host_workflow)["datagrip-host-api-evidence"]
        if (release_single_line_scalar(datagrip, "if", 4) is not None
                or re.search(r"(?m)^    (?:if|continue-on-error):", datagrip)):
            raise ValueError("independent DataGrip job must execute")
        for name, command in (
            ("Check inventory negative controls", "python3 scripts/test_database_host_api_inventory.py"),
            ("Collect exact DataGrip 2026.2.5 host API evidence", "python3 scripts/datagrip_host_api_evidence.py"),
            ("Collect exact DataGrip 2026.3 host API evidence", "python3 scripts/datagrip_host_api_evidence.py --release 2026.3"),
        ):
            step = release_named_step(datagrip, name)
            if (release_active_fields(step, 8) != {"run"}
                    or release_single_line_scalar(step, "run", 8) != command):
                raise ValueError("DataGrip host proof command or guard differs")
        gate_step = release_named_step(gate, "Require every merge-gate component to succeed")
        if release_block_mapping(gate_step, "env", 8).get("IDEA_HOST_VERIFIED") != "${{ needs.test.outputs.idea_host_verified }}":
            raise ValueError("Merge Gate is missing its Test output binding")
        gate_lines = release_shell_lines(gate_step)
        start = 'case "$HOST_API_REQUIRED" in'
        expected = [
            start,
            "true)",
            'if [ "$DOCS_ONLY" != false ] || [ "$IDEA_HOST_VERIFIED" != true ]; then',
            'echo "::error::Applicable IDEA Host API evidence is missing or scope is inconsistent."',
            "failed=1",
            "fi",
            ";;",
            "false)",
            'if [ -n "$IDEA_HOST_VERIFIED" ]; then',
            'echo "::error::IDEA Host API receipt is unexpected on this route."',
            "failed=1",
            "fi",
            ";;",
            "*)",
            'echo "::error::IDEA Host API evidence applicability is unknown."',
            "failed=1",
            ";;",
            "esac",
            'require_conditional "Starter E2E" "$STARTER_E2E_REQUIRED" "$STARTER_E2E_RESULT"',
        ]
        if (gate_lines.count(start) != 1
                or gate_lines[gate_lines.index(start):gate_lines.index(start) + len(expected)] != expected
                or 'require_conditional "Host API Evidence" "$HOST_API_REQUIRED" "$HOST_API_RESULT"' not in gate_lines):
            raise ValueError("Merge Gate must require applicable IDEA receipt and independent DataGrip")
    except ValueError as error:
        raise ValueError(f"IDEA host co-location contract: {error}") from error



RESOLVER = ".github/workflows/java-lts.yml"
RESOLVER_BLOB = "00f2397d37f525d56e73bf16a537f9b6df02af60"
DIRECT_LTS = "$" + "{{ needs.java-lts.outputs.major }}"
FORWARDED_LTS = "$" + "{{ inputs.java_lts }}"
RESOLVER_CALL = "  java-lts:\n    uses: $/" + RESOLVER + "\n    permissions: {}"
PURE_WORKFLOWS = {
    ".github/workflows/host-api-evidence.yml",
    ".github/workflows/starter-e2e.yml",
    ".github/workflows/qodana-scan.yml",
}
LOCAL_LTS_CALLS = {"$/" + p for p in PURE_WORKFLOWS | {RESOLVER}}


def direct_needs(job):
    match = re.findall(r"(?m)^    needs: (.+)$", job)
    if len(match) != 1:
        return set()
    return {value.strip() for value in match[0].strip("[] ").split(",")}


def check_dependency_lifecycle(root):
    """Verify exact canonical LTS resolver and direct/forwarded consumers."""
    with open(os.path.join(root, ".github", "dependency-update-policy.json"), encoding="utf-8") as handle:
        entries = json.load(handle)["entries"]
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("invalid dependency lifecycle registry")
    by_id = {entry.get("id"): entry for entry in entries}
    if len(by_id) != len(entries) or not {"java-lts-major", "github-hosted-linux-arm64",
                                        "java-lts-metadata-runner", "plugin-java-target"} <= by_id.keys():
        raise ValueError("dependency lifecycle ownership missing or duplicated")
    java, arm = by_id["java-lts-major"], by_id["github-hosted-linux-arm64"]
    for entry, strategy in ((java, "CHANNEL"), (arm, "UPDATE_PR"),
                            (by_id["java-lts-metadata-runner"], "CHANNEL"),
                            (by_id["plugin-java-target"], "REVIEWED_FREEZE")):
        if entry.get("strategy") != strategy or not all(
            isinstance(entry.get(key), str) and entry[key].strip()
            for key in ("authority", "mechanism", "owner", "validation")
        ):
            raise ValueError("dependency lifecycle ownership evidence incomplete")
    if (java.get("source") != RESOLVER
            or java.get("authority") != "https://api.adoptium.net/v3/info/available_releases"
            or java.get("provenance") != {"resolver": "adoptium-lts/v1", "resolver_path": RESOLVER}
            or os.path.exists(os.path.join(root, ".java-version"))):
        raise ValueError("Java lifecycle must use the canonical live resolver, not a static file")
    with open(os.path.join(root, RESOLVER), "rb") as handle:
        blob = handle.read()
    if hashlib.sha1(b"blob " + str(len(blob)).encode() + b"\0" + blob).hexdigest() != RESOLVER_BLOB:
        raise ValueError("Java lifecycle canonical resolver identity drift")
    metadata = by_id["java-lts-metadata-runner"]
    if (metadata.get("source") != RESOLVER or metadata.get("source_paths") != [RESOLVER]
            or metadata.get("provenance") != {"label": "ubuntu-latest"}):
        raise ValueError("Java lifecycle metadata runner drift")
    label = arm.get("provenance", {}).get("label")
    if not isinstance(label, str) or not re.fullmatch(r"ubuntu-\d{2}[.]\d{2}-arm", label):
        raise ValueError("ARM64 lifecycle selector must be an explicit hosted label")

    observed_java, observed_arm = {RESOLVER}, set()
    forwarded = set()
    checked_total = 0
    workflow_dir = os.path.join(root, ".github", "workflows")
    for name in sorted(os.listdir(workflow_dir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = ".github/workflows/" + name
        with open(os.path.join(root, path), encoding="utf-8") as handle:
            text = handle.read()
        jobs = read_jobs(text)
        pure = path in PURE_WORKFLOWS
        if pure and ("  workflow_call:\n    inputs:\n      java_lts:\n        required: true\n        type: string\n" not in text
                     or re.search(r"(?m)^  (?:workflow_dispatch|pull_request|push|schedule):", text)):
            raise ValueError(f"{path}: Java lifecycle reusable input must be required and pure")
        checked_java = 0
        forwarded_here = 0
        for job_id, job in jobs.items():
            if re.search(r"(?m)^    uses: \$/[.]github/workflows/(?:host-api-evidence|starter-e2e|qodana-scan)[.]yml$", job):
                target = re.findall(r"(?m)^    uses: \$/([.]github/workflows/[^ ]+[.]yml)$", job)
                if (pure or len(target) != 1 or target[0] not in PURE_WORKFLOWS
                        or "java-lts" not in direct_needs(job)
                        or re.findall(r"(?m)^      java_lts: (.+)$", job) != [DIRECT_LTS]):
                    raise ValueError(f"{path}: Java lifecycle forwarded input drift")
                forwarded.add((path, target[0]))
                forwarded_here += 1
            for step in re.split(r"(?m)^      - ", job)[1:]:
                if not re.search(r"(?m)^(?:        )?uses: actions/setup-java@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?$", step):
                    continue
                checked_java += 1
                expected = FORWARDED_LTS if pure else DIRECT_LTS
                if (re.findall(r"(?m)^          java-version: (.+)$", step) != [expected]
                        or re.search(r"(?m)^          java-version-file:", step)
                        or re.findall(r"(?m)^          distribution: (.+)$", step) != ["zulu"]
                        or re.findall(r"(?m)^          check-latest: (.+)$", step) != ["true"]
                        or re.findall(r"(?m)^      JAVA_LTS_MAJOR: (.+)$", job) != [expected]
                        or (not pure and "java-lts" not in direct_needs(job))
                        or re.search(r"(?m)^    continue-on-error:", job)
                        or re.search(r"(?m)^        continue-on-error:", step)
                        or (re.search(r"(?m)^    if:.*\b(?:always|failure|cancelled)\s*\(", job)
                            and not (path == ".github/workflows/release.yml" and job_id == "publish"
                                     and release_single_line_scalar(job, "if", 4) == RELEASE_PUBLISH_IF))
                        or re.search(r"(?m)^        if:.*\b(?:always|failure|cancelled)\s*\(", step)):
                    raise ValueError(f"{path}: Java lifecycle resolver/patch policy drift")
        if checked_java != text.count("actions/setup-java@"):
            raise ValueError(f"{path}: unsupported Java lifecycle declaration")
        checked_total += checked_java
        if checked_java or forwarded_here:
            observed_java.add(path)
            if not pure and (jobs.get("java-lts", "").strip() != RESOLVER_CALL.strip()
                             or text.count("uses: $/" + RESOLVER) != 1):
                raise ValueError(f"{path}: Java lifecycle exact resolver call drift")
            if pure and "java-lts" in jobs:
                raise ValueError(f"{path}: Java lifecycle duplicate resolver in reusable workflow")
        elif "java-lts" in jobs:
            raise ValueError(f"{path}: Java lifecycle orphan resolver")
        arm_labels = re.findall(r"(?m)^    runs-on: (ubuntu-\d{2}[.]\d{2}-arm)[ \t]*$", text)
        if len(arm_labels) != len(re.findall(r"ubuntu-\d{2}[.]\d{2}-arm\b", text)) or any(v != label for v in arm_labels):
            raise ValueError(f"{path}: ARM64 lifecycle label drift or unsupported declaration")
        if arm_labels:
            observed_arm.add(path)
    expected_forwarded = {
        (".github/workflows/build.yml", ".github/workflows/host-api-evidence.yml"),
        (".github/workflows/build.yml", ".github/workflows/starter-e2e.yml"),
        (".github/workflows/starter-e2e-dispatch.yml", ".github/workflows/starter-e2e.yml"),
        (".github/workflows/qodana-full.yml", ".github/workflows/qodana-scan.yml"),
        (".github/workflows/release.yml", ".github/workflows/qodana-scan.yml"),
        (".github/workflows/marketplace-candidate.yml", ".github/workflows/qodana-scan.yml"),
    }
    if checked_total != 13 or forwarded != expected_forwarded:
        raise ValueError("Java lifecycle consumer inventory/forwarding drift")
    for entry, observed, kind in ((java, observed_java, "Java"), (arm, observed_arm, "ARM64")):
        paths = entry.get("source_paths")
        if (not isinstance(paths, list) or len(paths) != len(set(paths))
                or set(paths) != observed or entry.get("source") not in observed):
            raise ValueError(f"{kind} lifecycle ownership scope differs from actual workflows")
    diag_canonical = ".github/workflows/erdmaid-111-codeql-diagnostic.yml"
    diag_exists = os.path.isfile(os.path.join(root, diag_canonical))
    diag_runner = by_id.get("erdmaid-111-diagnostic-linux-x64")
    if diag_exists and diag_runner is None:
        raise ValueError("diagnostic runner registration missing")
    if not diag_exists and diag_runner is not None:
        raise ValueError("stale diagnostic runner registration without workflow")
    if diag_runner is not None:
        diag_path = diag_runner.get("source")
        diag_prov = diag_runner.get("provenance") if isinstance(diag_runner.get("provenance"), dict) else {}
        diag_job = diag_prov.get("job")
        diag_label = diag_prov.get("label")
        if (diag_path != diag_canonical
                or diag_runner.get("source_paths") != [diag_canonical]
                or not isinstance(diag_job, str)
                or not isinstance(diag_label, str)
                or not re.fullmatch(r"ubuntu-\d{2}[.]\d{2}", diag_label)):
            raise ValueError("diagnostic runner provenance registration drift")
        with open(os.path.join(root, diag_canonical), encoding="utf-8") as handle:
            diag_jobs = read_jobs(handle.read())
        if diag_job not in diag_jobs or re.findall(r"(?m)^    runs-on: (\S+)[ \t]*$", diag_jobs[diag_job]) != [diag_label]:
            raise ValueError("diagnostic runner job or runs-on label differs from workflow")
    with open(os.path.join(root, "gradle.properties"), encoding="utf-8") as handle:
        releases = re.findall(r"(?m)^pluginJavaRelease\s*=\s*([1-9][0-9]*)\s*$", handle.read())
    with open(os.path.join(root, "qodana.yml"), encoding="utf-8") as handle:
        qodana = re.findall(r'(?m)^projectJDK: "([1-9][0-9]*)"$', handle.read())
    target = by_id["plugin-java-target"]
    if (len(releases) != 1 or releases != qodana
            or target.get("provenance") != {"property": "pluginJavaRelease", "platform_since_build": "262"}
            or target.get("revisit", {}).get("constraint") != "EVIDENCE"):
        raise ValueError("plugin Java target compatibility authority drift")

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
        check_qodana_release_boundary(args.root)
        check_native_gradle_validation(args.root)
        check_full_qualification_intent(args.root)
        check_idea_host_colocation(args.root)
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
