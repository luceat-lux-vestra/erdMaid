#!/usr/bin/env python3
"""Canonical label maintenance and static privileged workflow-scope validation."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / ".github" / "repository-policy.json"
API = "https://api.github.com"


def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def api_request(path: str, token: str, method: str = "GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = response.read()
            return None if not payload else json.loads(payload)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        raise RuntimeError(f"GitHub API {method} {path} failed: HTTP {error.code}: {detail}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"GitHub API {method} {path} failed: {error.reason}") from error


def validate_actions_event_policy_contract(policy):
    errors = []
    expected = policy.get("actions_event_policy")
    if type(expected) is not dict or set(expected) != {
        "id", "name", "target", "source_type", "source", "enforcement",
        "workflow_paths", "allowed_events", "retired_workflow_paths",
    }:
        return ["actions event-policy contract is missing or has unexpected fields"]
    if "actions_event_policy" in policy.get("manual_live_assertions", {}):
        errors.append("duplicate Actions event-policy authority; use the canonical record")
    if type(expected["id"]) is not int or expected["id"] <= 0:
        errors.append("actions_event_policy.id must be a positive integer")
    if type(expected["name"]) is not str or not expected["name"].strip():
        errors.append("actions_event_policy.name must be nonempty")
    for key, wanted in (
        ("target", "actions"), ("source_type", "Repository"),
        ("source", policy["repository"]["full_name"]), ("enforcement", "active"),
    ):
        if expected[key] != wanted:
            errors.append(f"actions_event_policy.{key}: expected {wanted!r}, observed {expected[key]!r}")

    # Independent least-privilege security invariant established by #120:
    # only the reviewed trusted-base metadata workflow has this exception.
    # Changing hosted resource identity requires updated live evidence, not a
    # source-code change to a numeric ID. Broadening privilege requires review.
    if expected["workflow_paths"] != [".github/workflows/pr-metadata.yml"]:
        errors.append("Actions event policy must scope to the audited metadata workflow only")
    if expected["allowed_events"] != ["pull_request_target"]:
        errors.append("Actions event policy must permit only pull_request_target")
    if expected["retired_workflow_paths"] != [".github/workflows/failure-triage.yml"]:
        errors.append("retired privileged failure-triage workflow must remain forbidden")
    if errors:
        return errors
    for rel in expected["workflow_paths"]:
        if not (ROOT / rel).is_file():
            errors.append(f"active Actions event-policy workflow is missing: {rel}")
    for rel in expected["retired_workflow_paths"]:
        if (ROOT / rel).exists():
            errors.append(f"retired Actions event-policy workflow unexpectedly exists: {rel}")
    return errors


def validate_labels(actual, expected):
    errors = []
    by_name = {label.get("name"): label for label in actual}
    for wanted in expected:
        found = by_name.get(wanted["name"])
        if found is None:
            errors.append(f"label missing: {wanted['name']}")
            continue
        if found.get("color", "").lower() != wanted["color"].lower():
            errors.append(f"label {wanted['name']} color drifted")
        if (found.get("description") or "") != wanted["description"]:
            errors.append(f"label {wanted['name']} description drifted")
    return errors


def read_all_labels(repo: str, token: str):
    labels = []
    page = 1
    while True:
        batch = api_request(f"/repos/{repo}/labels?per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise TypeError("GitHub labels response is not a list")
        labels.extend(batch)
        if len(batch) < 100:
            return labels
        page += 1


def validate_invocation_repository(policy):
    expected = policy["repository"]["full_name"]
    actual = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if actual and actual != expected:
        raise ValueError(f"GITHUB_REPOSITORY mismatch: expected {expected!r}, observed {actual!r}")


def sync_labels(policy, token):
    repo = policy["repository"]["full_name"]
    current = {label["name"]: label for label in read_all_labels(repo, token)}
    changed = 0
    for wanted in policy["labels"]:
        existing = current.get(wanted["name"])
        if existing is None:
            api_request(f"/repos/{repo}/labels", token, "POST", wanted)
            print(f"created label {wanted['name']}")
            changed += 1
            continue
        if existing.get("color", "").lower() != wanted["color"].lower() or (existing.get("description") or "") != wanted["description"]:
            api_request(
                f"/repos/{repo}/labels/{urllib.parse.quote(wanted['name'], safe='')}",
                token,
                "PATCH",
                {"new_name": wanted["name"], "color": wanted["color"], "description": wanted["description"]},
            )
            print(f"updated label {wanted['name']}")
            changed += 1
    errors = validate_labels(read_all_labels(repo, token), policy["labels"])
    if errors:
        raise RuntimeError("label synchronization postcondition failed: " + "; ".join(errors))
    print(f"label synchronization verified: {changed} change(s); extra maintainer labels preserved")


def main():
    if len(sys.argv) != 2 or sys.argv[1] != "sync-labels":
        print("usage: repository_policy.py sync-labels", file=sys.stderr)
        return 2
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("REPOSITORY POLICY ERROR: GITHUB_TOKEN is required for label synchronization", file=sys.stderr)
        return 1
    try:
        policy = load_json(POLICY_PATH)
        validate_invocation_repository(policy)
        sync_labels(policy, token)
        return 0
    except (OSError, json.JSONDecodeError, RuntimeError, KeyError, TypeError, ValueError) as error:
        print(f"REPOSITORY POLICY ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
