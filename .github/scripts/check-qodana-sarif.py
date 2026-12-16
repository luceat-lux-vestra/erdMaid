#!/usr/bin/env python3
"""Fail-closed verifier for erdMaid Qodana SARIF evidence.

erdMaid permits lower-severity inspection findings during baseline adoption but
rejects every High/Critical Qodana result. Scanner exit status alone is not
sufficient evidence: the SARIF must be present, valid SARIF 2.1.0, structurally
well formed, and contain zero High/Critical findings.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


# JetBrains native severity mapping:
# https://www.jetbrains.com/help/qodana/qodana-inspection-output.html
BLOCKED = {"High", "Critical"}
SEVERITIES = BLOCKED | {"Moderate", "Low", "Info"}
IDE_SEVERITIES = {
    "ERROR": "Critical", "WARNING": "High", "WEAK WARNING": "Moderate",
    "WEAK_WARNING": "Moderate", "TYPO": "Low", "INFORMATION": "Info", "OTHER": "Info",
}
SARIF_LEVELS = {"error": "Critical", "warning": "High", "note": "Info"}

def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def valid_message(message: Any) -> bool:
    # Require self-contained text for the Qodana evidence contract. ID-only
    # SARIF messages can be valid with a resolved descriptor/tool-component
    # reference, but this bounded verifier does not resolve those references.
    # Reject them rather than accepting an unresolvable message.
    return (
        isinstance(message, dict)
        and isinstance(message.get("text"), str) and bool(message["text"].strip())
        and all(key not in message or isinstance(message[key], str)
                for key in ("text", "id", "markdown"))
        and ("arguments" not in message or (
            isinstance(message["arguments"], list)
            and all(isinstance(arg, str) for arg in message["arguments"])))
        and ("properties" not in message or isinstance(message["properties"], dict))
    )


def valid_absolute_uri(uri: Any) -> bool:
    if not isinstance(uri, str) or not uri or any(ch.isspace() for ch in uri):
        return False
    parsed = urlparse(uri)
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", parsed.scheme)) and bool(
        parsed.netloc or parsed.path
    )


def valid_notification(item: Any, invocation: dict[str, Any]) -> bool:
    if not isinstance(item, dict) or not valid_message(item.get("message")):
        return False
    if "descriptor" in item and not isinstance(item["descriptor"], dict):
        return False
    if "level" in item:
        level = item["level"]
    elif "descriptor" not in item and invocation.get("notificationConfigurationOverrides", []) == []:
        # SARIF 2.1.0 §§3.58.6/3.27.10: absent, unconfigured severity defaults
        # to warning. This bounded verifier does not resolve descriptor/override
        # references; never guess when an effective error might be hidden.
        level = "warning"
    else:
        return False
    return isinstance(level, str) and level in {"note", "warning", "none"}


def check(path: Path, expected_sha: str) -> dict[str, Any]:
    require(re.fullmatch(r"[0-9a-f]{40}", expected_sha), "Invalid expected Qodana source SHA")
    require(path.is_file(), "Qodana SARIF is missing")
    require(path.stat().st_size > 0, "Qodana SARIF is empty")
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Qodana SARIF is unreadable or malformed") from exc

    require(isinstance(payload, dict), "Qodana SARIF root must be an object")
    require(payload.get("version") == "2.1.0", "Qodana SARIF must use SARIF 2.1.0")
    runs = payload.get("runs")
    require(isinstance(runs, list) and runs, "Qodana SARIF must contain at least one run")

    result_count = 0
    high_critical = 0
    severity_counts: dict[str, int] = {}
    for index, run in enumerate(runs):
        require(isinstance(run, dict), f"Qodana SARIF run {index} must be an object")
        # SARIF permits a scanner to omit VCS metadata. The workflow also
        # checks the actual checkout. Never accept contradictory revisions.
        provenance = run.get("versionControlProvenance", [])
        require(isinstance(provenance, list), "Invalid Qodana versionControlProvenance")
        for entry in provenance:
            require(isinstance(entry, dict), "Invalid Qodana VCS entry")
            require(
                valid_absolute_uri(entry.get("repositoryUri")),
                "Qodana VCS entry requires valid absolute repositoryUri",
            )
            if "revisionId" in entry:
                require(entry["revisionId"] == expected_sha, "Qodana source revision mismatch")
        tool = run.get("tool")
        driver = tool.get("driver") if isinstance(tool, dict) else None
        require(isinstance(driver, dict) and driver.get("name") in {"QDJVM", "QDJVMC"},
                "Qodana JVM driver identity is missing or invalid")
        invocations = run.get("invocations")
        require(isinstance(invocations, list) and len(invocations) == 1,
                "Qodana invocation evidence is missing or ambiguous")
        invocation = invocations[0]
        require(isinstance(invocation, dict) and invocation.get("executionSuccessful") is True
                and type(invocation.get("exitCode")) is int and invocation["exitCode"] == 0,
                "Qodana invocation failed")
        overrides = invocation.get("notificationConfigurationOverrides", [])
        require(isinstance(overrides, list) and all(
            isinstance(override, dict)
            and isinstance(override.get("descriptor"), dict)
            and isinstance(override.get("configuration"), dict)
            and isinstance(override["configuration"].get("level"), str)
            and override["configuration"]["level"] in {"none", "note", "warning", "error"}
            for override in overrides), "Qodana notification configuration overrides are malformed")
        for notification_key in ("toolExecutionNotifications", "toolConfigurationNotifications"):
            notifications = invocation.get(notification_key, [])
            require(isinstance(notifications, list) and all(
                valid_notification(item, invocation)
                for item in notifications), f"Qodana {notification_key} contains errors or invalid records")
        run_properties = run.get("properties", {})
        require(isinstance(run_properties, dict), "Qodana run properties must be an object")
        require(run_properties.get("qodana.sanity.results", []) == [],
                "Qodana reported project sanity problems")
        results = run.get("results")
        require(isinstance(results, list), f"Qodana SARIF run {index} results must be an array")
        for result in results:
            require(isinstance(result, dict), "Qodana SARIF result must be an object")
            message = result.get("message")
            require(valid_message(message), "Qodana SARIF result message is missing or invalid")
            properties = result.get("properties", {})
            require(isinstance(properties, dict), "Qodana SARIF result properties must be an object")
            candidates = []
            if "qodanaSeverity" in properties:
                severity = properties["qodanaSeverity"]
                require(isinstance(severity, str) and severity in SEVERITIES,
                        "Unrecognized Qodana severity")
                candidates.append(severity)
            if "ideaSeverity" in properties:
                severity = properties["ideaSeverity"]
                require(isinstance(severity, str) and severity in IDE_SEVERITIES,
                        "Unrecognized IntelliJ severity")
                candidates.append(IDE_SEVERITIES[severity])
            if "level" in result:
                level = result["level"]
                require(isinstance(level, str) and level in SARIF_LEVELS,
                        "Unrecognized SARIF severity")
                candidates.append(SARIF_LEVELS[level])
            require(bool(candidates), "Qodana result has no recognized severity")
            order = ("Info", "Low", "Moderate", "High", "Critical")
            severity = max(candidates, key=order.index)
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
            if severity in BLOCKED:
                high_critical += 1
            result_count += 1

    require(
        high_critical == 0,
        f"Qodana SARIF contains {high_critical} High/Critical finding(s)",
    )
    return {
        "sarif_version": "2.1.0",
        "runs": len(runs),
        "results": result_count,
        "high_critical": high_critical,
        "severity_counts": dict(sorted(severity_counts.items())),
        "sarif_sha256": hashlib.sha256(raw).hexdigest(),
    }


def self_test() -> None:
    def report(results, **extra):
        return {"version": "2.1.0", "runs": [{
            "tool": {"driver": {"name": "QDJVM"}},
            "invocations": [{"executionSuccessful": True, "exitCode": 0}],
            "results": results, **extra,
        }]}

    def finding(**properties):
        return {"ruleId": "Example", "message": {"text": "Example finding"}, "properties": properties}

    sha = "a" * 40
    repo_uri = "https://github.com/luceat-lux-vestra/erdMaid.git"
    cases = [
        ("matching-revision", report([], versionControlProvenance=[{"repositoryUri": repo_uri, "revisionId": sha}]), True),
        ("missing-repo-uri", report([], versionControlProvenance=[{"revisionId": sha}]), False),
        ("relative-repo-uri", report([], versionControlProvenance=[{"repositoryUri": "erdMaid.git", "revisionId": sha}]), False),
        ("blank-repo-uri", report([], versionControlProvenance=[{"repositoryUri": " ", "revisionId": sha}]), False),
        ("bad-vcs-list", report([], versionControlProvenance={}), False),
        ("bad-vcs-record", report([], versionControlProvenance=[None]), False),
        ("null-revision", report([], versionControlProvenance=[{"repositoryUri": repo_uri, "revisionId": None}]), False),
        ("conflicting-revision", report([], versionControlProvenance=[
            {"repositoryUri": repo_uri, "revisionId": sha}, {"repositoryUri": repo_uri, "revisionId": "b" * 40}]), False),
        ("later-run-mismatch", {"version": "2.1.0", "runs": report([])["runs"] +
            report([], versionControlProvenance=[{"repositoryUri": repo_uri, "revisionId": "b" * 40}])["runs"]}, False),
        ("empty-valid", report([]), True),
        ("lower-severity", report([finding(qodanaSeverity="Low"),
                                   finding(ideaSeverity="WEAK WARNING")]), True),
        ("high", report([finding(qodanaSeverity="High")]), False),
        ("critical", report([finding(qodanaSeverity="Critical")]), False),
        ("native-warning", report([finding(ideaSeverity="WARNING")]), False),
        ("native-error", report([finding(ideaSeverity="ERROR")]), False),
        ("sarif-warning", report([{"message": {"text": "Example finding"}, "level": "warning"}]), False),
        ("sarif-error", report([{"message": {"text": "Example finding"}, "level": "error"}]), False),
        ("conflicting-level", report([{"message": {"text": "Example finding"}, "level": "error", "properties": {"qodanaSeverity": "Low"}}]), False),
        ("missing-message", report([{"level": "note"}]), False),
        ("empty-message", report([{"level": "note", "message": {}}]), False),
        ("invalid-message", report([{"level": "note", "message": "bad"}]), False),
        ("sarif-note", report([{"level": "note", "message": {"text": "Example finding"}}]), True),
        ("unresolved-id-message", report([{"level": "note", "message": {"id": "Example", "arguments": ["value"]}}]), False),
        ("text-with-id", report([{"level": "note", "message": {"text": "Example", "id": "Example", "arguments": ["value"]}}]), True),
        ("markdown-only", report([{"level": "note", "message": {"markdown": "Example"}}]), False),
        ("bad-markdown", report([{"level": "note", "message": {"text": "Example", "markdown": 7}}]), False),
        ("bad-id", report([{"level": "note", "message": {"text": "Example", "id": 7}}]), False),
        ("bad-arguments", report([{"level": "note", "message": {"text": "Example", "arguments": [7]}}]), False),
        ("bad-message-properties", report([{"level": "note", "message": {"text": "Example", "properties": []}}]), False),
        ("missing-severity", report([finding()]), False),
        ("unknown-severity", report([finding(qodanaSeverity="unknown")]), False),
        ("unknown-native", report([finding(ideaSeverity="unknown")]), False),
        ("bad-properties", report([{"message": {"text": "Example finding"}, "properties": []}]), False),
        ("non-array-results", report({}), False),
        ("wrong-driver", report([], tool={"driver": {"name": "Other"}}), False),
        ("legacy-community-driver", report([], tool={"driver": {"name": "QDJVMC"}}), True),
        ("missing-tool", report([], tool={}), False),
        ("failed-invocation", report([], invocations=[{"executionSuccessful": False, "exitCode": 1}]), False),
        ("missing-invocation", report([], invocations=[]), False),
        ("note-notification", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": "note", "message": {"text": "Example"}}]}]), True),
        ("missing-notification-message", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": "note"}]}]), False),
        ("bad-notification-message", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": "note", "message": {"markdown": "Example"}}]}]), False),
        ("bad-notification-level", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": [], "message": {"text": "Example"}}]}]), False),
        ("error-notification", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": "error", "message": {"text": "Example"}}]}]), False),
        ("configuration-note", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolConfigurationNotifications": [{"level": "note", "message": {"text": "Example"}}]}]), True),
        ("configuration-error", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolConfigurationNotifications": [{"level": "error", "message": {"text": "Example"}}]}]), False),
        ("configuration-id-only", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolConfigurationNotifications": [{"level": "note", "message": {"id": "Missing"}}]}]), False),
        ("execution-id-only", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolExecutionNotifications": [{"level": "note", "message": {"id": "Missing"}}]}]), False),
        ("configuration-malformed", report([], invocations=[{"executionSuccessful": True, "exitCode": 0,
                    "toolConfigurationNotifications": {}}]), False),
        ("sanity", report([], properties={"qodana.sanity.results": [{}]}), False),
        ("no-runs", {"version": "2.1.0", "runs": []}, False),
        ("empty-run", {"version": "2.1.0", "runs": [{}]}, False),
        ("wrong-version", {"version": "2.0.0", "runs": []}, False),
    ]
    for notification_key in ("toolExecutionNotifications", "toolConfigurationNotifications"):
        for name, fields, overrides, should_pass in (
            ("default-level", {}, {}, True),
            ("default-with-empty-overrides", {}, {"notificationConfigurationOverrides": []}, True),
            ("null-level", {"level": None}, {}, False),
            ("explicit-error", {"level": "error"}, {}, False),
            ("descriptor-dependent", {"descriptor": {"id": "Diagnostic"}}, {}, False),
            ("null-descriptor", {"descriptor": None}, {}, False),
            ("explicit-note-null-descriptor", {"level": "note", "descriptor": None}, {}, False),
            ("explicit-note-valid-descriptor", {"level": "note", "descriptor": {"id": "Diagnostic"}}, {}, True),
            ("override-dependent", {}, {"notificationConfigurationOverrides": [
                {"descriptor": {"id": "Diagnostic"}, "configuration": {"level": "error"}}
            ]}, False),
            ("malformed-overrides", {}, {"notificationConfigurationOverrides": None}, False),
        ):
            cases.append((f"{notification_key}-{name}", report([], invocations=[{
                "executionSuccessful": True, "exitCode": 0, **overrides,
                notification_key: [{"message": {"text": "Example"}, **fields}],
            }]), should_pass))
    valid_override = {"descriptor": {"id": "Diagnostic"}, "configuration": {"level": "error"}}
    for notification_key in (None, "toolExecutionNotifications", "toolConfigurationNotifications"):
        for name, overrides, should_pass in (
            ("empty-overrides", [], True),
            ("valid-override", [valid_override], True),
            ("null-overrides", None, False),
            ("object-overrides", {}, False),
            ("string-overrides", "bad", False),
            ("nonobject-override", [None], False),
            ("missing-descriptor", [{"configuration": {}}], False),
            ("missing-configuration", [{"descriptor": {"id": "Diagnostic"}}], False),
            ("malformed-configuration", [{"descriptor": {"id": "Diagnostic"}, "configuration": None}], False),
            ("missing-override-level", [{"descriptor": {"id": "Diagnostic"}, "configuration": {}}], False),
            ("malformed-level", [{"descriptor": {"id": "Diagnostic"}, "configuration": {"level": []}}], False),
        ):
            invocation = {"executionSuccessful": True, "exitCode": 0,
                          "notificationConfigurationOverrides": overrides}
            if notification_key is not None:
                invocation[notification_key] = [{"level": "note", "message": {"text": "Example"},
                                                 "descriptor": {"id": "Diagnostic"}}]
            cases.append((f"{notification_key}-{name}", report([], invocations=[invocation]), should_pass))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, payload, should_pass in cases:
            path = root / f"{name}.sarif.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            passed = True
            try:
                check(path, sha)
            except ValueError:
                passed = False
            if passed != should_pass:
                raise AssertionError(f"self-test case {name} expected pass={should_pass}, got {passed}")

        malformed = root / "malformed.sarif.json"
        malformed.write_text("{", encoding="utf-8")
        try:
            check(malformed, sha)
        except ValueError:
            pass
        else:
            raise AssertionError("malformed SARIF must fail")

        try:
            check(root / "missing.sarif.json", sha)
        except ValueError:
            pass
        else:
            raise AssertionError("missing SARIF must fail")

    print("erdMaid Qodana SARIF self-test passed.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sarif-file", type=Path)
    parser.add_argument("--expected-sha")
    parser.add_argument("--verdict-file", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return 0
    if args.sarif_file is None:
        parser.error("--sarif-file is required unless --self-test is used")

    if args.expected_sha is None:
        parser.error("--expected-sha is required unless --self-test is used")
    verdict = check(args.sarif_file, args.expected_sha)
    encoded = json.dumps(verdict, sort_keys=True)
    print(encoded)
    if args.verdict_file is not None:
        args.verdict_file.write_text(encoded + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
