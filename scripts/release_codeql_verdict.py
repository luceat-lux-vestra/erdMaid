#!/usr/bin/env python3
"""Fail-closed release candidate CodeQL SARIF verdict. No publishing capability.

A weekly, manual, or automatic full CodeQL run analyzes a trusted protected-main SHA and retains the
unaltered SARIF as evidence. This gate rejects corrupt reports, missing security
severity, and any High/Critical finding; it does not grant release authorization.
"""
import argparse
import hashlib
import json
import math
import re
import sys
import tempfile
from pathlib import Path

LANGUAGES = {"actions", "java-kotlin"}
COMMIT = re.compile(r"[0-9a-f]{40}\Z")


def parse_security_severity(score, rule_id: str) -> float:
    """Normalize one SARIF severity value without accepting invalid JSON types."""
    # A JSON boolean is not a numeric CVSS severity, even though
    # Python's float() would silently coerce it to 0.0 or 1.0.
    if isinstance(score, bool):
        raise ValueError(f"unparseable security severity: {rule_id}")
    try:
        value = float(score)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"unparseable security severity: {rule_id}") from exc
    if not math.isfinite(value) or not 0 <= value <= 10:
        raise ValueError(f"out-of-range security severity: {rule_id}")
    return value


def read_sarif(directory: Path) -> bytes:
    """Read the single original evidence file; retain its unmodified bytes."""
    files = sorted(directory.rglob("*.sarif"))
    if len(files) != 1:
        raise ValueError(f"expected exactly one SARIF file, got {len(files)}")
    path = files[0]
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("empty or unreadable SARIF")
    return path.read_bytes()


def verified_codeql_run(raw: bytes, language: str) -> dict:
    """Validate SARIF version, run cardinality, producer and category."""
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != "2.1.0":
        raise ValueError("not SARIF version 2.1.0")
    runs = data.get("runs")
    if not isinstance(runs, list) or len(runs) != 1 or not isinstance(runs[0], dict):
        raise ValueError("expected exactly one CodeQL SARIF run")
    run = runs[0]
    driver = run.get("tool", {}).get("driver", {})
    if not isinstance(driver, dict) or driver.get("name") != "CodeQL":
        raise ValueError("not CodeQL output")
    automation_id = run.get("automationDetails", {}).get("id")
    if not isinstance(automation_id, str) or automation_id not in {"/language:" + language, "/language:" + language + "/"}:
        raise ValueError("SARIF category does not match scanned language")
    return run


def extracted_files(invocation, diagnostic, suffixes) -> set[str]:
    """Collect only valid file-extraction diagnostics for one invocation."""
    extracted = set()
    notifications = invocation.get("toolExecutionNotifications")
    if not isinstance(notifications, list):
        raise ValueError("CodeQL extraction diagnostics are missing")
    for note in notifications:
        if not isinstance(note, dict):
            raise ValueError("malformed CodeQL extraction diagnostic")
        if note.get("descriptor", {}).get("id") != diagnostic:
            continue
        locations = note.get("locations")
        if not isinstance(locations, list):
            raise ValueError("malformed CodeQL extracted-file locations")
        for location in locations:
            if not isinstance(location, dict):
                raise ValueError("malformed CodeQL extraction file location")
            uri = (location.get("physicalLocation", {})
                   .get("artifactLocation", {}).get("uri"))
            if isinstance(uri, str) and uri.endswith(suffixes):
                extracted.add(uri)
    return extracted


def require_extracted_files(run: dict, language: str) -> None:
    """Require successful invocations and actual requested-language coverage."""
    invocations = run.get("invocations", [])
    if not isinstance(invocations, list) or len(invocations) == 0 or any(
        not isinstance(x, dict) or x.get("executionSuccessful") is not True for x in invocations
    ):
        raise ValueError("CodeQL analysis reports an unsuccessful invocation")
    # Original CodeQL diagnostic events prove that at least one file for the
    # requested language was actually extracted. A loaded query pack and an
    # empty result set alone do not establish coverage (zero-file scans).
    diagnostic, suffixes = {
        "actions": ("actions/diagnostics/successfully-extracted-files", (".yml", ".yaml")),
        "java-kotlin": ("java/diagnostics/successfully-extracted-files", (".kt",)),
    }[language]
    extracted = set()
    for invocation in invocations:
        extracted.update(extracted_files(invocation, diagnostic, suffixes))
    if not extracted:
        raise ValueError(f"no verified {language} files extracted by CodeQL")


def verified_query_rules(run: dict, language: str):
    """Return the unique expected query pack's rules and exact index map."""
    # CodeQL SARIF puts query rules in tool.extensions[].rules, not in
    # tool.driver.rules. A clean scan may contain zero results and no driver rules.
    tool = run.get("tool", {})
    extensions = tool.get("extensions")
    if not isinstance(extensions, list):
        raise ValueError("missing CodeQL query pack metadata")
    query_pack = {
        "actions": "codeql/actions-queries",
        "java-kotlin": "codeql/java-queries",
        "javascript-typescript": "codeql/javascript-queries",
        "rust": "codeql/rust-queries",
    }[language]
    packs = [(i, component) for i, component in enumerate(extensions)
             if isinstance(component, dict) and component.get("name") == query_pack]
    if len(packs) != 1:
        raise ValueError("missing or duplicate expected CodeQL query pack")
    component_index, component = packs[0]
    rules = component.get("rules")
    if not isinstance(rules, list) or len(rules) == 0:
        raise ValueError("no CodeQL rule metadata")
    by_id = {}
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict) or not isinstance(rule.get("id"), str) or not rule["id"]:
            raise ValueError("malformed CodeQL rule")
        if rule["id"] in by_id:
            raise ValueError("duplicate CodeQL rule ID")
        by_id[rule["id"]] = (index, rule)
    return component_index, rules, by_id


def verified_result_rule(result, component_index, by_id):
    """Bind an individual result to the verified query-pack rule identity."""
    if not isinstance(result, dict) or not isinstance(result.get("ruleId"), str):
        raise ValueError("result missing rule ID")
    rule_id = result["ruleId"]
    entry = by_id.get(rule_id)
    if entry is None:
        raise ValueError(f"result references unknown rule: {rule_id}")
    rule_index, rule = entry
    reference = result.get("rule")
    if not isinstance(reference, dict) or reference.get("id") != rule_id:
        raise ValueError(f"result has invalid SARIF rule reference: {rule_id}")
    tool_component = reference.get("toolComponent")
    if (not isinstance(tool_component, dict)
            or tool_component.get("index") != component_index
            or reference.get("index") != rule_index):
        raise ValueError(f"result rule reference points outside verified CodeQL query pack: {rule_id}")
    return rule_id, rule


def result_security_scores(result, rule, rule_id):
    """Collect explicit rule/result scores and require one for security findings."""
    properties = rule.get("properties", {})
    if not isinstance(properties, dict):
        raise ValueError("rule properties are malformed")
    result_properties = result.get("properties", {})
    if not isinstance(result_properties, dict):
        raise ValueError("result properties are malformed")
    tags = properties.get("tags", [])
    if not isinstance(tags, list):
        raise ValueError("rule tags are malformed")
    security = "security" in tags or any(
        isinstance(t, str) and (t.startswith("external/cwe/") or t.startswith("cwe/"))
        for t in tags
    )
    # SARIF CodeQL security-severity can be stored at rule level; any explicit
    # result-level override must also be validated rather than silently ignored.
    scores = [item["security-severity"] for item in (properties, result_properties)
              if "security-severity" in item]
    if security and not scores:
        raise ValueError(f"security finding has no severity: {rule_id}")
    return scores


def check(directory: Path, language: str, candidate_sha: str) -> dict:
    if language not in LANGUAGES:
        raise ValueError("unexpected language")
    if not COMMIT.fullmatch(candidate_sha):
        raise ValueError("candidate must be an exact immutable SHA")
    raw = read_sarif(directory)
    run = verified_codeql_run(raw, language)
    require_extracted_files(run, language)
    component_index, rules, by_id = verified_query_rules(run, language)
    results = run.get("results")
    if not isinstance(results, list):
        raise ValueError("missing or malformed result set")
    high = []
    for result in results:
        rule_id, rule = verified_result_rule(result, component_index, by_id)
        for score in result_security_scores(result, rule, rule_id):
            val = parse_security_severity(score, rule_id)
            if val >= 7.0:
                high.append((rule_id, val))
    if high:
        findings = ", ".join(f"{rid}({score:g})" for rid, score in high[:8])
        raise ValueError(f"High/Critical CodeQL findings ({len(high)}): {findings}")
    return {"candidate_sha": candidate_sha, "language": language,
            "sarif_sha256": hashlib.sha256(raw).hexdigest(), "results": len(results),
            "rules": len(rules), "high_or_critical": 0}


def _probe_fixture_verdict(path: Path, doc, expected_failure, language, current_sha) -> None:
    """Run one offline fixture, checking both rejection and accepted identity."""
    path.write_text(json.dumps(doc), encoding="utf-8")
    try:
        verdict = check(path.parent, language, current_sha)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        if expected_failure is None or expected_failure not in str(error):
            raise AssertionError(f"unexpected verdict: {error}") from error
    else:
        if expected_failure is not None:
            raise AssertionError(f"failure not detected: {expected_failure}")
        expected_fields = {
            "high_or_critical": 0,
            "candidate_sha": current_sha,
            "language": language,
            "sarif_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for field, expected in expected_fields.items():
            if verdict[field] != expected:
                raise AssertionError(f"unexpected verdict field: {field}")


def self_test() -> None:
    sha = "a" * 40
    def fixture(language="java-kotlin", score="5.0", results=True, security=True):
        rule = {"id": "java/test", "properties": {
            "tags": ["security"] if security else ["correctness"]}}
        if score is not None:
            rule["properties"]["security-severity"] = score
        return {"version": "2.1.0", "runs": [{
            "tool": {"driver": {"name": "CodeQL"}, "extensions": [
                {"name": "codeql/java-queries", "rules": [rule]}]},
            "automationDetails": {"id": "/language:" + language + "/"},
            "invocations": [{"executionSuccessful": True,
                             "toolExecutionNotifications": [{
                                 "descriptor": {"id": (
                                     "actions/diagnostics/successfully-extracted-files"
                                     if language == "actions" else
                                     "java/diagnostics/successfully-extracted-files")},
                                 "locations": [{"physicalLocation": {"artifactLocation": {
                                     "uri": (".github/workflows/codeql.yml" if language == "actions"
                                             else "src/main/kotlin/Sample.kt")
                                 }}}]
                             }]}],
            "results": [{"ruleId": "java/test", "rule": {
                "id": "java/test", "index": 0, "toolComponent": {"index": 0}
            }}] if results else []}]}

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "result.sarif"
        def probe(doc, expected_failure=None, language="java-kotlin", current_sha=sha):
            _probe_fixture_verdict(path, doc, expected_failure, language, current_sha)

        probe(fixture())
        # Real CodeQL 2.27.2 clean SARIF has zero driver rules/results but
        # retains query descriptors in tool.extensions[].rules.
        probe(fixture(results=False))
        for language, pack in (
            ("actions", "codeql/actions-queries"),
            ("java-kotlin", "codeql/java-queries"),
        ):
            clean = fixture(language=language, results=False)
            clean["runs"][0]["tool"]["extensions"][0]["name"] = pack
            probe(clean, language=language)
        probe(fixture(score="7.0"), "High/Critical")
        probe(fixture(score="9.8"), "High/Critical")
        invalid_extraction_and_pack = fixture()
        invalid_extraction_and_pack["runs"][0]["invocations"] = []
        invalid_extraction_and_pack["runs"][0]["tool"]["extensions"] = []
        probe(invalid_extraction_and_pack, "unsuccessful invocation")
        high_then_malformed = fixture(score="9.8")
        high_then_malformed["runs"][0]["results"].append({"ruleId": "java/unknown"})
        probe(high_then_malformed, "result references unknown rule")
        probe(fixture(score=None), "no severity")
        null_rule_score = fixture()
        null_rule_score["runs"][0]["tool"]["extensions"][0]["rules"][0]["properties"]["security-severity"] = None
        probe(null_rule_score, "unparseable security severity")
        null_result_score = fixture()
        null_result_score["runs"][0]["results"][0]["properties"] = {"security-severity": None}
        probe(null_result_score, "unparseable security severity")
        for score in (5, 5.0, "5.0"):
            probe(fixture(score=score))
            numeric_result_score = fixture()
            numeric_result_score["runs"][0]["results"][0]["properties"] = {"security-severity": score}
            probe(numeric_result_score)
        for score in (True, False):
            probe(fixture(score=score), "unparseable security severity")
            boolean_result_score = fixture()
            boolean_result_score["runs"][0]["results"][0]["properties"] = {"security-severity": score}
            probe(boolean_result_score, "unparseable security severity")
        probe(fixture(score="NaN"), "out-of-range")
        probe(fixture(score="-1"), "out-of-range")
        probe(fixture(score="not-a-number"), "unparseable")
        probe(fixture(security=False, score=None))
        probe(fixture(), "candidate must be", current_sha="main")
        probe(fixture(), "category does not match", language="actions")
        bad = fixture()
        bad["runs"][0]["tool"]["extensions"][0]["name"] = "codeql/other-queries"
        probe(bad, "missing or duplicate expected CodeQL query pack")
        bad = fixture()
        bad["runs"][0]["results"][0]["rule"]["toolComponent"]["index"] = 5
        probe(bad, "outside verified CodeQL query pack")
        bad = fixture()
        bad["runs"][0]["invocations"][0]["executionSuccessful"] = False
        probe(bad, "unsuccessful invocation")
        bad = fixture()
        bad["runs"][0]["invocations"][0]["toolExecutionNotifications"] = []
        probe(bad, "no verified java-kotlin files extracted")
        bad = fixture()
        bad["runs"][0]["invocations"][0]["toolExecutionNotifications"][0][
            "locations"][0]["physicalLocation"]["artifactLocation"]["uri"] = "NoKotlin.java"
        probe(bad, "no verified java-kotlin files extracted")
        bad = fixture()
        bad["runs"][0]["results"][0]["ruleId"] = "missing"
        probe(bad, "unknown rule")
        bad = fixture()
        bad["runs"][0]["tool"]["extensions"][0]["rules"] = []
        probe(bad, "no CodeQL rule")
        bad = fixture()
        bad["runs"][0].pop("results")
        probe(bad, "missing or malformed result")
        path.write_text("{bad", encoding="utf-8")
        try:
            check(Path(tmp), "java-kotlin", sha)
        except json.JSONDecodeError:
            pass
        else:
            raise AssertionError("malformed SARIF accepted")
        path.unlink()
        try:
            check(Path(tmp), "java-kotlin", sha)
        except ValueError as error:
            if "exactly one" not in str(error):
                raise AssertionError(f"unexpected missing SARIF verdict: {error}") from error
        else:
            raise AssertionError("missing SARIF accepted")
        print("release CodeQL SARIF negative controls passed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--sarif-dir", type=Path)
    parser.add_argument("--language")
    parser.add_argument("--candidate-sha")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.sarif_dir or not args.language or not args.candidate_sha:
        parser.error("--sarif-dir, --language and --candidate-sha are required")
    try:
        verdict = check(args.sarif_dir, args.language, args.candidate_sha)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        print(f"::error::Release CodeQL evidence rejected: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print("Release CodeQL evidence accepted: " + json.dumps(verdict, sort_keys=True))


if __name__ == "__main__":
    main()
