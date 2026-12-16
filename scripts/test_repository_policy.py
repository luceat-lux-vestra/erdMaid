#!/usr/bin/env python3
"""Deterministic negative controls for repository_policy.py."""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repository_policy as rp  # noqa: E402


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    policy = json.loads(rp.POLICY_PATH.read_text(encoding="utf-8"))
    require(policy["version"] == 1, "repository policy version must be explicit")
    label_names = [label["name"] for label in policy["labels"]]
    require(len(label_names) == len(set(label_names)), "canonical label names must be unique")
    require(all(label["description"].strip() for label in policy["labels"]), "canonical labels require descriptions")

    require(
        rp.validate_actions_event_policy_contract(policy) == [],
        "checked-in Actions event-policy contract must match current trusted workflow ownership",
    )
    bad_actions_policy = copy.deepcopy(policy)
    bad_actions_policy["actions_event_policy"]["workflow_paths"].append(
        ".github/workflows/failure-triage.yml"
    )
    require(
        rp.validate_actions_event_policy_contract(bad_actions_policy),
        "retired failure-triage path must not be re-admitted to the Actions event policy",
    )
    replacement_id = copy.deepcopy(policy)
    replacement_id["actions_event_policy"]["id"] += 1
    require(rp.validate_actions_event_policy_contract(replacement_id) == [],
            "hosted policy identity is configuration, not a compiled-in number")
    for value in (None, False, 0, -1, "5151"):
        invalid = copy.deepcopy(policy)
        invalid["actions_event_policy"]["id"] = value
        require(rp.validate_actions_event_policy_contract(invalid), "malformed policy identity must fail")
    for key in policy["actions_event_policy"]:
        missing = copy.deepcopy(policy)
        del missing["actions_event_policy"][key]
        require(rp.validate_actions_event_policy_contract(missing), f"missing event-policy field {key} must fail")
    for key, value in (
        ("allowed_events", ["pull_request_target", "push"]),
        ("workflow_paths", [".github/workflows/build.yml"]),
        ("retired_workflow_paths", []),
        ("source", "other/repo"), ("target", "branch"),
        ("source_type", "Organization"), ("enforcement", "disabled"), ("name", ""),
    ):
        invalid = copy.deepcopy(policy)
        invalid["actions_event_policy"][key] = value
        require(rp.validate_actions_event_policy_contract(invalid), f"event-policy {key} drift must fail")
    duplicate = copy.deepcopy(policy)
    duplicate["manual_live_assertions"]["actions_event_policy"] = {}
    require(rp.validate_actions_event_policy_contract(duplicate), "duplicate event-policy authority must fail")

    wanted = [{"name": "area:ci", "color": "5319e7", "description": "CI"}]
    require(rp.validate_labels([{"name": "area:ci", "color": "5319E7", "description": "CI"}], wanted) == [], "healthy label fixture must pass")
    require(rp.validate_labels([], wanted), "missing canonical label must fail")
    require(rp.validate_labels([{"name": "area:ci", "color": "ffffff", "description": "CI"}], wanted), "label metadata drift must fail")

    # Explicitly mocked API fixture: prove read-after-write detects drift even
    # when the mutation endpoint returns normally. No production API calls.
    from unittest.mock import patch
    label_policy = {"repository": {"full_name": "fixture/repo"}, "labels": wanted}
    with patch.object(rp, "read_all_labels", side_effect=[[], wanted]) as read, \
         patch.object(rp, "api_request") as mutate:
        rp.sync_labels(label_policy, "fixture-token")
        require(read.call_count == 2 and mutate.call_count == 1, "sync must read before and after mutation")
    with patch.object(rp, "read_all_labels", side_effect=[[], []]), \
         patch.object(rp, "api_request"):
        try:
            rp.sync_labels(label_policy, "fixture-token")
        except RuntimeError as error:
            require("postcondition failed" in str(error), "wrong synchronization error")
        else:
            raise AssertionError("successful mutation response must not hide missing label")
    with patch.object(rp, "read_all_labels", side_effect=[wanted, wanted]) as read, \
         patch.object(rp, "api_request") as mutate:
        rp.sync_labels(label_policy, "fixture-token")
        require(read.call_count == 2 and mutate.call_count == 0, "unchanged labels still require live readback")

    print("repository policy negative controls OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
