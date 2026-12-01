#!/usr/bin/env python3
"""Read-only PR CodeQL artifact compatibility fixture; never production evidence.

This is a bounded CodeQL reference adapter. Other privileged workflow classes
must get their own reviewed adapters before claiming dynamic compatibility.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from release_codeql_gate import eligible_run
from release_codeql_verdict import check

SHA = re.compile(r"[0-9a-f]{40}\Z")
CODEQL_WORKFLOW = ".github/workflows/codeql.yml"
CODEQL_INPUTS = frozenset({
    CODEQL_WORKFLOW,
    ".github/workflows/java-lts.yml",
    ".java-version",  # historical removed input; never used at runtime
    "scripts/release_codeql_verdict.py",
    "scripts/release_codeql_gate.py",
    "scripts/trusted_workflow_validation.py",
    "scripts/trusted_codeql_runtime_validation.py",
    "scripts/test_trusted_workflow_validation.py",
})
DOMAIN = "untrusted-pr-fixture-only"


def require(condition, message):
    if not condition:
        raise ValueError(message)


PINNED_ACTION = re.compile(
    r"(?m)^([ \t]*(?:- )?uses: )([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@"
    r"([0-9a-f]{40})(?:[ \t]+#[^\n]*)?$"
)


def normalize_codeql_maintenance(source, *, candidate):
    """Compare complete sources; normalize the independently validated Java provision.

    A source migration is not a patch allowlist. Keep triggers, permissions,
    conditions, action identities, analysis languages, upload and release
    semantics in the comparison. The old numeric declaration is understood
    only on the base side of this source comparison, never as a runtime fallback.
    """
    require(isinstance(source, str) and source, "missing complete CodeQL source")
    resolver_call = (
        "  java-lts:\n    uses: $/.github/workflows/java-lts.yml\n"
        "    permissions: {}\n\n"
    )
    selected = "$" + "{{ needs.java-lts.outputs.major }}"
    if "  java-lts:\n" in source:
        require(source.count(resolver_call) == 1 and
                source.count("uses: $/.github/workflows/java-lts.yml") == 1,
                "CodeQL must call exact read-only LTS resolver")
        needs = "  analyze:\n    needs: [ scan-guard, java-lts ]\n"
        env = "    env:\n      JAVA_LTS_MAJOR: " + selected + "\n"
        require(source.count(needs) == 1 and source.count(env) == 1,
                "CodeQL must require resolver and bind the selected JVM")
        java = re.compile(
            r"(?m)^      - name: Setup Java\n"
            r"(        if: [^\n]+\n)"
            r"(        uses: actions/setup-java@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?\n)"
            r"        with:\n"
            r"          distribution: zulu\n"
            r"          check-latest: true\n"
            r"          java-version: " + re.escape(selected) + r"\n"
        )
        matches = list(java.finditer(source))
        require(len(matches) == source.count("actions/setup-java@") == 1
                and ".java-version" not in source, "CodeQL live LTS setup drift")
        match = matches[0]
        source = (source[:match.start()] + "      - name: Setup Java\n" + match[1] + match[2] +
                  "        with:\n          distribution: zulu\n"
                  "          java-version: <reviewed-current-lts>\n"
                  "          check-latest: true\n" + source[match.end():])
        source = source.replace(resolver_call, "").replace(needs, "  analyze:\n    needs: scan-guard\n")
        source = source.replace(env, "    env:\n")
        return PINNED_ACTION.sub(lambda m: m[1] + m[2] + "@<reviewed-immutable-pin>", source)
    require(not candidate, "candidate CodeQL must use current LTS resolver")
    # Historical exact-base source comparison only; never a runtime fallback.
    provisioning = re.compile(
        r"(?m)^      - name: Fetch exact maintenance Java selector\n"
        r"(?P<condition>        if: [^\n]+\n)"
        r"        uses: actions/checkout@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?\n"
        r"        with:\n"
        r"          ref: \$\{\{ github.workflow_sha \}\}\n"
        r"          path: [.]maintenance-source\n"
        r"          sparse-checkout: [.]java-version\n"
        r"          sparse-checkout-cone-mode: false\n"
        r"          persist-credentials: false\n\n"
        r"      - name: Verify maintenance selector source\n"
        r"(?P=condition)"
        r"        env:\n"
        r"          MAINTENANCE_SHA: \$\{\{ github.workflow_sha \}\}\n"
        r"        run: [|]\n"
        r"          set -euo pipefail\n"
        r'          test "\$\(git -C [.]maintenance-source rev-parse HEAD\)" = "\$MAINTENANCE_SHA"\n'
        r"          test -s [.]maintenance-source/[.]java-version\n\n"
    )
    java = re.compile(
        r"(?m)^      - name: Setup Java(?: [1-9][0-9]*)?\n"
        r"(        if: [^\n]+\n)"
        r"(        uses: actions/setup-java@[0-9a-f]{40}(?:[ \t]+#[^\n]*)?\n)"
        r"        with:\n"
        r"          distribution: zulu\n"
        r"(          check-latest: true\n)?"
        r"(          java-version(?:-file: [.]maintenance-source/[.]java-version|: [1-9][0-9]*))\n"
    )
    matches = list(java.finditer(source))
    require(len(matches) == source.count("actions/setup-java@") == 1,
            "unsupported CodeQL Java setup contract")
    match = matches[0]
    sources = list(provisioning.finditer(source))
    if sources:
        require(len(sources) == 1 and sources[0].end() == match.start()
                and sources[0]["condition"] == match[1]
                and match[3] and match[4] == "          java-version-file: .maintenance-source/.java-version",
                "CodeQL maintenance selector must be bound to the exact active workflow revision")
        start = sources[0].start()
    else:
        require(re.fullmatch(r"          java-version: [1-9][0-9]*", match[4]),
                "unsupported historical CodeQL base declaration")
        start = match.start()
    source = (source[:start] + "      - name: Setup Java\n" + match[1] + match[2] +
              "        with:\n          distribution: zulu\n"
              "          java-version: <reviewed-current-lts>\n"
              "          check-latest: true\n" + source[match.end():])
    return PINNED_ACTION.sub(lambda m: m[1] + m[2] + "@<reviewed-immutable-pin>", source)


def classify(pull, pages, expected_head, expected_base, base_codeql, head_codeql):
    require(isinstance(expected_head, str) and SHA.fullmatch(expected_head), "invalid expected PR HEAD")
    require(isinstance(expected_base, str) and SHA.fullmatch(expected_base), "invalid expected PR base")
    require(isinstance(pull, dict) and isinstance(pull.get("head"), dict)
            and isinstance(pull.get("base"), dict), "missing PR metadata")
    require(pull["head"].get("sha") == expected_head, "PR HEAD changed during classification")
    require(pull["base"].get("sha") == expected_base, "PR base changed during classification")
    expected_count = pull.get("changed_files")
    require(type(expected_count) is int and 0 < expected_count <= 3000, "invalid or unsupported PR file count")
    require(isinstance(pages, list) and pages and all(isinstance(p, list) for p in pages), "invalid paginated file listing")
    files = [entry for page in pages for entry in page]
    require(len(files) == expected_count, "incomplete PR file listing")
    paths = set()
    seen = set()
    for f in files:
        require(isinstance(f, dict), "malformed PR file entry")
        name = f.get("filename")
        status = f.get("status")
        require(isinstance(name, str) and name and not name.startswith("/") and ".." not in name.split("/"), "unsafe filename")
        require(name not in seen, "duplicate PR file entry")
        seen.add(name)
        require(status in {"added", "modified", "removed", "renamed", "copied", "changed", "unchanged"}, "unknown PR file status")
        paths.add(name)
        if name == CODEQL_WORKFLOW:
            require(status == "modified", "unsupported CodeQL workflow change type")
        if status == "renamed":
            old = f.get("previous_filename")
            require(isinstance(old, str) and old and not old.startswith("/") and ".." not in old.split("/"), "rename missing previous path")
            require(old != CODEQL_WORKFLOW, "unsupported CodeQL workflow rename")
            paths.add(old)
    require(isinstance(base_codeql, str) and base_codeql and isinstance(head_codeql, str) and head_codeql,
            "missing complete exact-revision CodeQL sources")
    require((base_codeql != head_codeql) == (CODEQL_WORKFLOW in paths),
            "CodeQL changed-file listing does not match complete sources")
    if CODEQL_WORKFLOW in paths:
        require(normalize_codeql_maintenance(base_codeql, candidate=False) ==
                normalize_codeql_maintenance(head_codeql, candidate=True),
                "CodeQL contract changes beyond reviewed maintenance inputs are not proven")
    return bool(paths & CODEQL_INPUTS)


def validate_action_pins(codeql_workflow, pr_workflow):
    def pins(source):
        by_action = {}
        for match in PINNED_ACTION.finditer(source):
            by_action.setdefault(match[2], set()).add(match[3])
        return by_action

    prod, pr = pins(codeql_workflow), pins(pr_workflow)
    require(prod and all(len(values) == 1 and pr.get(action) == values
                         for action, values in prod.items()),
            "production CodeQL action identity/pin lacks matching PR execution coverage")
    uploads = prod.get("actions/upload-artifact", set())
    step = re.search(r"- name: Upload PR-only CodeQL artifact fixture\s*\n"
                     r"\s+if: .*?\n\s+uses:\s*actions/upload-artifact@([0-9a-f]{40})", pr_workflow)
    require(len(uploads) == 1 and step is not None and step.group(1) in uploads,
            "PR fixture upload pin does not match production CodeQL upload pin")


def sarif_document():
    return {"version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "CodeQL"}, "extensions": [{
            "name": "codeql/actions-queries", "rules": [{"id": "actions/fixture",
                "properties": {"tags": ["correctness"]}}]}]},
        "automationDetails": {"id": "/language:actions/"},
        "invocations": [{"executionSuccessful": True, "toolExecutionNotifications": [{
            "descriptor": {"id": "actions/diagnostics/successfully-extracted-files"},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": ".github/workflows/codeql.yml"}}}]
        }]}], "results": []}]}


def prepare(folder, sha):
    require(SHA.fullmatch(sha) is not None, "invalid PR source SHA")
    folder.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(sarif_document(), sort_keys=True, separators=(",", ":")) + "\n").encode()
    (folder / "fixture.sarif").write_bytes(payload)
    verdict = check(folder, "actions", sha)
    require(verdict["high_or_critical"] == 0, "fixture verdict failed")
    manifest = {"schema": 1, "trust_domain": DOMAIN, "production_evidence": False,
                "event": "pull_request", "source_sha": sha,
                "sarif_sha256": hashlib.sha256(payload).hexdigest()}
    (folder / "fixture-manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")


def verify(folder, sha):
    require(SHA.fullmatch(sha) is not None, "invalid PR source SHA")
    require(folder.is_dir(), "missing downloaded artifact")
    require({p.name for p in folder.iterdir()} == {"fixture.sarif", "fixture-manifest.json"}, "unexpected artifact files")
    manifest = json.loads((folder / "fixture-manifest.json").read_text(encoding="utf-8"))
    require(manifest == {"schema": 1, "trust_domain": DOMAIN, "production_evidence": False,
                         "event": "pull_request", "source_sha": sha,
                         "sarif_sha256": hashlib.sha256((folder / "fixture.sarif").read_bytes()).hexdigest()},
            "PR artifact manifest or SHA-256 mismatch")
    check(folder, "actions", sha)
    # Even a synthetic clean SARIF cannot become authenticated production proof.
    require(not eligible_run({"workflow_id": 77, "path": ".github/workflows/codeql.yml",
                              "event": "pull_request", "head_sha": sha,
                              "display_title": "CodeQL source " + sha}, sha, 77),
            "PR result was admitted as trusted CodeQL evidence")


def self_test():
    import tempfile
    sha, base_sha = "a" * 40, "b" * 40
    pull = {"head": {"sha": sha}, "base": {"sha": base_sha}, "changed_files": 1}
    base_source = (
        "name: CodeQL\npermissions: {}\njobs:\n  analyze:\n"
        "    needs: scan-guard\n    permissions:\n      security-events: write\n"
        "    env:\n      EXPECTED_SHA: fixture\n    steps:\n"
        "      - name: Setup Java 25\n"
        "        if: matrix.language == 'java-kotlin'\n"
        "        uses: actions/setup-java@" + "a" * 40 + " # v6.3.0\n"
        "        with:\n          distribution: zulu\n          java-version: 25\n"
        "      - name: Init\n        uses: github/codeql-action/init@" + "a" * 40 + " # v4.39.3\n"
        "        with:\n          languages: java-kotlin\n"
        "      - name: Analyze\n        uses: github/codeql-action/analyze@" + "a" * 40 + " # v4.39.3\n"
        "        with:\n          upload: always\n"
    )
    provision = (
        "      - name: Fetch exact maintenance Java selector\n"
        "        if: matrix.language == 'java-kotlin'\n"
        "        uses: actions/checkout@" + "a" * 40 + " # v7.0.1\n"
        "        with:\n"
        "          ref: $\u007b\u007b github.workflow_sha \u007d\u007d\n"
        "          path: .maintenance-source\n"
        "          sparse-checkout: .java-version\n"
        "          sparse-checkout-cone-mode: false\n"
        "          persist-credentials: false\n\n"
        "      - name: Verify maintenance selector source\n"
        "        if: matrix.language == 'java-kotlin'\n"
        "        env:\n"
        "          MAINTENANCE_SHA: $\u007b\u007b github.workflow_sha \u007d\u007d\n"
        "        run: |\n"
        "          set -euo pipefail\n"
        '          test "$(git -C .maintenance-source rev-parse HEAD)" = "$MAINTENANCE_SHA"\n'
        "          test -s .maintenance-source/.java-version\n\n"
    )
    legacy_source = base_source.replace("      - name: Setup Java 25\n", provision + "      - name: Setup Java\n").replace(
        "          java-version: 25\n",
        "          check-latest: true\n          java-version-file: .maintenance-source/.java-version\n")
    selected = "$" + "{{ needs.java-lts.outputs.major }}"
    head_source = legacy_source.replace(provision, "").replace(
        "jobs:\n", "jobs:\n  java-lts:\n    uses: $/.github/workflows/java-lts.yml\n    permissions: {}\n\n"
    ).replace("    needs: scan-guard\n", "    needs: [ scan-guard, java-lts ]\n").replace(
        "    env:\n", "    env:\n      JAVA_LTS_MAJOR: " + selected + "\n"
    ).replace("java-version-file: .maintenance-source/.java-version", "java-version: " + selected)
    changed = [[{"filename": CODEQL_WORKFLOW, "status": "modified"}]]
    assert classify(pull, changed, sha, base_sha, legacy_source, head_source)
    assert classify(pull, changed, sha, base_sha, base_source, head_source)
    assert classify(pull, changed, sha, base_sha, head_source,
                    head_source.replace("a" * 40, "c" * 40))
    assert classify(pull, [[{"filename": ".github/workflows/java-lts.yml", "status": "modified"}]],
                    sha, base_sha, head_source, head_source)
    assert not classify(pull, [[{"filename": "README.md", "status": "modified"}]],
                        sha, base_sha, head_source, head_source)
    for badpull, badpages, badhead, badbase, before, after in (
        (pull, [[]], sha, base_sha, base_source, head_source),
        (pull, [[{"filename": "foo", "status": "unknown"}]], sha, base_sha, head_source, head_source),
        (pull, [[{"filename": "foo", "status": "renamed"}]], sha, base_sha, head_source, head_source),
        (pull, [[{"filename": "foo", "status": "renamed", "previous_filename": CODEQL_WORKFLOW}]],
         sha, base_sha, head_source, head_source),
        (pull, changed, "d" * 40, base_sha, base_source, head_source),
        (pull, changed, sha, "d" * 40, base_source, head_source),
        (pull, [[{"filename": "README.md", "status": "modified"}]],
         sha, base_sha, base_source, head_source),
        (pull, changed, sha, base_sha, "", head_source),
        ({**pull, "changed_files": 2}, changed, sha, base_sha, base_source, head_source),
        (pull, [[{"filename": "../bad", "status": "added"}]], sha, base_sha, head_source, head_source),
    ):
        try:
            classify(badpull, badpages, badhead, badbase, before, after)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe changed-file listing or source was accepted")
    for bad in (
        head_source.replace("check-latest: true", "check-latest: false"),
        head_source.replace("java-lts.yml", "other-version.yml"),
        head_source.replace("distribution: zulu", "distribution: temurin"),
        head_source.replace("java-version: " + selected, "java-version: 99"),
        head_source.replace("    needs: [ scan-guard, java-lts ]", "    needs: scan-guard"),
        head_source.replace("    permissions: {}\n", "    permissions: write-all\n"),
        head_source.replace("JAVA_LTS_MAJOR: " + selected, "JAVA_LTS_MAJOR: 99"),
        head_source.replace("security-events: write", "contents: write"),
        head_source.replace("languages: java-kotlin", "languages: actions"),
        head_source.replace("upload: always", "upload: never"),
        head_source.replace("matrix.language == 'java-kotlin'", "always()"),
        head_source.replace("github/codeql-action/init@" + "a" * 40, "github/codeql-action/init@v4"),
    ):
        try:
            classify(pull, changed, sha, base_sha, base_source, bad)
        except ValueError:
            pass
        else:
            raise AssertionError("unsupported CodeQL source change was accepted")
    validate_action_pins("uses: actions/upload-artifact@" + "a" * 40,
                         "- name: Upload PR-only CodeQL artifact fixture\n        if: true\n        uses: actions/upload-artifact@" + "a" * 40)
    try:
        validate_action_pins("uses: actions/upload-artifact@" + "b" * 40,
                             "- name: Upload PR-only CodeQL artifact fixture\n        if: true\n        uses: actions/upload-artifact@" + "a" * 40)
    except ValueError:
        pass
    else:
        raise AssertionError("drifted upload action was accepted")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        prepare(folder, sha)
        verify(folder, sha)
        (folder / "fixture.sarif").write_text("{}", encoding="utf-8")
        try:
            verify(folder, sha)
        except ValueError:
            pass
        else:
            raise AssertionError("tampered artifact was accepted")
    print("trusted-workflow PR fixture self-tests passed")


def main():
    p = argparse.ArgumentParser()
    subs = p.add_subparsers(dest="command", required=True)
    c = subs.add_parser("classify")
    c.add_argument("--pull", required=True, type=Path)
    c.add_argument("--pages", required=True, type=Path)
    c.add_argument("--head", required=True)
    c.add_argument("--base", required=True)
    c.add_argument("--base-codeql", required=True, type=Path)
    c.add_argument("--head-codeql", required=True, type=Path)
    for name in ("prepare", "verify"):
        cmd = subs.add_parser(name)
        cmd.add_argument("--dir", required=True, type=Path)
        cmd.add_argument("--head", required=True)
    pin = subs.add_parser("check-pins")
    pin.add_argument("--codeql", type=Path, required=True)
    pin.add_argument("--pr-workflow", type=Path, required=True)
    subs.add_parser("self-test")
    args = p.parse_args()
    try:
        if args.command == "classify":
            required = classify(json.loads(args.pull.read_text()), json.loads(args.pages.read_text()),
                                args.head, args.base, args.base_codeql.read_text(encoding="utf-8"),
                                args.head_codeql.read_text(encoding="utf-8"))
            print("required=" + str(required).lower())
        elif args.command == "prepare":
            prepare(args.dir, args.head)
        elif args.command == "verify":
            verify(args.dir, args.head)
        elif args.command == "check-pins":
            validate_action_pins(args.codeql.read_text(encoding="utf-8"),
                                 args.pr_workflow.read_text(encoding="utf-8"))
        else:
            self_test()
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print("::error::Trusted workflow fixture rejected: " + str(exc), file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
