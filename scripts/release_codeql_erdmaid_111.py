"""One-release diagnostic alternative. The protected verifier owns this code.

No approval record is shipped by default. This is not a CodeQL check update,
not a new scan dispatcher and not a Marketplace publication capability.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from release_codeql_verdict import check

REPOSITORY = "luceat-lux-vestra/erdMaid"
OWNER_ID = 7198776
TAG = "v1.1.1"
SOURCE = "927a1556eb56f180a5c0732d36f440f02decfd7c"
TREE = "ee4d975f95dbf22f124d9363bbae20470bf89026"
WORKFLOW_BLOB = "944c46928d38d1720d5f741d443ed283eb299ffa"
PRIVATE_PROOF_ENV = "ERDMAID_111_LOCAL_CODEQL_PROOF_B64"
# Exact bytes for the one-release transport only; PROOF below also authenticates
# each decompressed evidence file independently of the archive format.
PRIVATE_PROOF_ARCHIVE_SHA = "3de029f38569c92b17daa193c4db5c9bb605513223d5ae8248f3d7bcd286bcb0"
PRIVATE_PROOF_ARCHIVE_SIZE = 20357
PRIVATE_PROOF_BASE64_SIZE = 27144
PROOF_ENTRY_LIMIT = 200_000
APPROVAL_DEADLINE = datetime(2026, 12, 29, tzinfo=timezone.utc)
APPROVAL_START = datetime(2026, 12, 21, tzinfo=timezone.utc)
BASELINE_ERROR = "Kotlin version 2.5.0 is too recent. CodeQL currently supports versions below 2.4.30"
ROOT = Path(__file__).resolve().parent / "release-codeql-erdmaid-111"
PROOF = {
    "exact/create.log": "64ea01138ea2bfd108f8661524a4c943b6ccd1a3b06b78aa888c71332a74d51f",
    "exact/exit-status": "53c234e5e8472b6ac51c1ae1cab3fe06fad053beb8ebfd8977b010655bfdd3c3",
    "local/compiler-only.diff": "e2111f14ee2de212e194f737c63394c94328264d9d1b85878ba26543c95143fd",
    "local/create.log": "fdcd62c03b456117f4933441e3be275fb5849b585a966b3f0e3392aa683a642a",
    "local/expected-kotlin.txt": "b4acb5367f092cd866e14378fc0fd43205bbb340c9850d46f71eebca9b8fa4ea",
    "local/extracted-kotlin.csv": "ff198f038759144cd63aeb8c87c5376f141e1795064e7124559473dceac25ba6",
    "local/resolved-queries.json": "895158593fe3626ecca1318fe8d576dcd0bfc9e11845205f5a95a129cf6249c2",
    "local/codeql-java-kotlin.sarif": "ab8d4b3f699794e2b29792ead9c1fb4020889d001bab75444c744e467948873c",
}
PROOFSET_SHA = hashlib.sha256(json.dumps(PROOF, sort_keys=True).encode()).hexdigest()


def require(condition, reason: str) -> None:
    if not condition:
        raise ValueError(f"erdMaid {TAG} local diagnostic: {reason}")


def timestamp(value) -> datetime:
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
            "approval timestamp must be exact UTC")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def exact_scope(sha: str, tag: str, repo: str) -> bool:
    return (sha, tag, repo.casefold()) == (SOURCE, TAG, REPOSITORY.casefold())


def approval_text(record: dict) -> str:
    return (f"Approve {REPOSITORY} {TAG} {SOURCE} tree {TREE} "
            f"local Kotlin 2.4.21 CodeQL 2.27.7 diagnostic {PROOFSET_SHA} "
            f"for hosted run {record['hosted_run']}; expires {record['expires_at']}.")


def verify_approval(record: dict, repo: str, gh_json, now: datetime) -> None:
    require(isinstance(record, dict) and set(record) ==
            {"schema", "issue", "comment", "hosted_run", "expires_at"}, "invalid approval record")
    require(type(record["schema"]) is int and record["schema"] == 1, "invalid approval schema")
    require(all(type(record[n]) is int and record[n] > 0
                for n in ("issue", "comment", "hosted_run")), "invalid approval identifiers")
    expiry = timestamp(record["expires_at"])
    require(now < expiry <= APPROVAL_DEADLINE, "approval expired or outside one-release window")
    repository = gh_json(f"repos/{repo}")
    owner = repository.get("owner") or {}
    require((repository.get("full_name") or "").casefold() == REPOSITORY.casefold() and
            owner.get("id") == OWNER_ID and owner.get("type") == "User", "owner identity mismatch")
    comment = gh_json(f"repos/{repo}/issues/comments/{record['comment']}")
    issue_api = f"https://api.github.com/repos/{repo}/issues/{record['issue']}"
    require(comment.get("id") == record["comment"] and
            (comment.get("issue_url") or "").casefold() == issue_api.casefold() and
            (comment.get("user") or {}).get("id") == OWNER_ID and
            (comment.get("user") or {}).get("type") == "User" and
            comment.get("author_association") == "OWNER", "one-release approval is not from the owner")
    created = timestamp(comment.get("created_at"))
    require(comment.get("created_at") == comment.get("updated_at") and
            APPROVAL_START <= created <= now < expiry <= created + timedelta(days=7),
            "edited, future or out-of-window owner approval")
    require((comment.get("body") or "").strip() == approval_text(record),
            "owner approval text does not bind this evidence, release and run")


def verify_local(evidence: Path, git) -> dict:
    require(git("rev-parse", "HEAD^{tree}") == TREE, "release tree does not match local proof")
    for name, digest in PROOF.items():
        path = evidence / name
        require(path.is_file() and not path.is_symlink() and
                path.resolve().is_relative_to(evidence.resolve()) and
                hashlib.sha256(path.read_bytes()).hexdigest() == digest,
                f"missing or different original evidence: {name}")
    exact = evidence / "exact"
    local = evidence / "local"
    require((exact / "exit-status").read_text().strip() == "2" and
            BASELINE_ERROR in (exact / "create.log").read_text() and
            not list(exact.rglob("*.sarif")), "original exact trace failure was not preserved")
    require("ERDMAID_CODEQL_ACTUAL_KOTLIN=2.4.21" in (local / "create.log").read_text(),
            "observed compiler version missing")
    expected = (local / "expected-kotlin.txt").read_text().splitlines()
    tracked = git("ls-tree", "-r", "--name-only", SOURCE).splitlines()
    production = sorted(x for x in tracked if
                        (x.startswith("src/main/") or "/src/main/" in x) and
                        x.endswith((".kt", ".java")))
    rows = list(csv.reader(io.StringIO((local / "extracted-kotlin.csv").read_text())))
    require(len(production) == 15 and rows and rows[0] == ["path"] and
            all(len(x) == 1 for x in rows[1:]) and
            sorted(x[0] for x in rows[1:]) == sorted(expected) == production,
            "actual successful extraction did not cover the exact production file set")
    sarif = json.loads((local / "codeql-java-kotlin.sarif").read_text())
    tool = sarif["runs"][0]["tool"]
    packs = [x.get("semanticVersion") for x in tool["extensions"]
             if x.get("name") == "codeql/java-queries"]
    require(tool["driver"].get("semanticVersion") == "2.27.7" and
            packs == ["1.12.2+ddc0325ff08acb437bfaf503904ab96360fb169a"],
            "local analysis CodeQL bundle or query pack differs")
    verdict = check(local, "java-kotlin", SOURCE)
    require(verdict["results"] == 0 and verdict["rules"] == 76 and verdict["high_or_critical"] == 0,
            "local SARIF no longer meets independently verified verdict")
    return {**verdict, "compiler": "2.4.21", "codeql": "2.27.7", "kotlin_files": len(production)}


def verify_private_bundle(encoded: str | None, git) -> dict:
    """Use the approved original bytes without accepting a path or printing proof."""
    require(isinstance(encoded, str) and len(encoded) == PRIVATE_PROOF_BASE64_SIZE,
            "missing or malformed private proof transport")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError(f"erdMaid {TAG} local diagnostic: malformed private proof transport") from None
    require(len(raw) == PRIVATE_PROOF_ARCHIVE_SIZE and
            hashlib.sha256(raw).hexdigest() == PRIVATE_PROOF_ARCHIVE_SHA,
            "private proof archive identity differs")
    with tempfile.TemporaryDirectory(prefix="erdmaid-111-local-proof-") as temp:
        evidence = Path(temp)
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                require(len(entries) == len(PROOF) and {i.filename for i in entries} == set(PROOF),
                        "private proof archive has unexpected entries")
                for entry in entries:
                    require(stat.S_IFMT(entry.external_attr >> 16) == stat.S_IFREG and
                            0 < entry.file_size <= PROOF_ENTRY_LIMIT,
                            "private proof archive entry is not a bounded regular file")
                    # No bulk extraction: every path is matched to the reviewed
                    # allowlist above and every byte is validated before writing.
                    with archive.open(entry) as member:
                        data = member.read(PROOF_ENTRY_LIMIT + 1)
                    require(len(data) == entry.file_size and
                            hashlib.sha256(data).hexdigest() == PROOF[entry.filename],
                            "private proof entry differs from original bytes")
                    path = evidence / entry.filename
                    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    with os.fdopen(fd, "wb") as out:
                        out.write(data)
        except zipfile.BadZipFile:
            raise ValueError(f"erdMaid {TAG} local diagnostic: malformed private proof archive") from None
        return verify_local(evidence, git)


def verify_hosted(record: dict, repo: str, workflow_id: int, gate) -> dict:
    rid = record["hosted_run"]
    run = gate.gh_json(f"repos/{repo}/actions/runs/{rid}")
    require(gate.eligible_run(run, SOURCE, workflow_id) and run.get("id") == rid and
            run.get("display_title") == gate.RUN_PREFIX + SOURCE and
            run.get("run_attempt") == 1 and run.get("status") == "completed" and
            run.get("conclusion") == "failure" and
            ((run.get("head_repository") or {}).get("full_name") or "").casefold() == repo.casefold(),
            "hosted exact-source run identity or failed status does not match")
    heads = [r for r in gate.find_runs(repo, SOURCE, workflow_id)
             if not gate.intentional_schedule_skip(repo, r)]
    require(len(heads) == 1 and heads[0].get("id") == rid and heads[0].get("run_attempt") == 1 and
            heads[0].get("conclusion") == "failure", "other or ambiguous exact-source run history")
    event = run.get("head_sha", "")
    require(isinstance(event, str) and bool(gate.SHA.fullmatch(event)),
            "invalid protected-main event SHA")
    require(subprocess.run(["git", "merge-base", "--is-ancestor", event, "FETCH_HEAD"],
                           check=False).returncode == 0, "CodeQL event is not from trusted main")
    workflow = gate.gh_json(f"repos/{repo}/contents/.github/workflows/codeql.yml?ref={event}")
    require(workflow.get("sha") == WORKFLOW_BLOB, "CodeQL runner workflow differs from reviewed source")
    payload = gate.gh_json(f"repos/{repo}/actions/runs/{rid}/jobs?filter=latest&per_page=100")
    jobs = payload.get("jobs")
    require(isinstance(jobs, list) and payload.get("total_count") == len(jobs) and len(jobs) == 4 and
            all(isinstance(j, dict) for j in jobs), "incomplete or unexpected CodeQL matrix")
    jmap = {j.get("name"): j for j in jobs}
    require(set(jmap) == {gate.GUARD_JOB, "java-lts / resolve", "CodeQL (actions)",
                         "CodeQL (java-kotlin)"}, "unexpected CodeQL job set")
    jdk = jmap["java-lts / resolve"]
    require(jdk.get("status") == "completed" and jdk.get("conclusion") == "success",
            "required Java toolchain resolution did not succeed")
    aux = [jmap[gate.GUARD_JOB], jmap["CodeQL (actions)"]]
    gate.verify_jobs({"jobs": aux, "total_count": len(aux)}, SOURCE, True, languages=("actions",))
    actions_steps = jmap["CodeQL (actions)"].get("steps") or []
    require(sum(s.get("name") == "Fail closed on invalid or High/Critical security evidence"
                and s.get("conclusion") == "success" for s in actions_steps) == 1,
            "native Actions SARIF verifier did not succeed")
    kotlin = jmap["CodeQL (java-kotlin)"]
    kid = kotlin.get("id")
    require(type(kid) is int and kid > 0 and kotlin.get("status") == "completed" and
            kotlin.get("conclusion") == "failure" and kotlin.get("head_sha") == event,
            "native exact Kotlin failure not present")
    steps = kotlin.get("steps")
    require(isinstance(steps, list) and all(isinstance(s, dict) for s in steps),
            "Kotlin job step evidence missing")
    smap = {s.get("name"): s.get("conclusion") for s in steps}
    require(len(smap) == len(steps) and
            [s.get("name") for s in steps if s.get("conclusion") == "failure"] == ["Analyze"] and
            all(s.get("conclusion") in {"success", "skipped", "failure"} for s in steps),
            "Kotlin job failed for an unrelated or ambiguous reason")
    for name in ("Verify exact protected-main candidate", "Verify exact checkout",
                 "Verify protected-main ancestry", "Record analyzed source", "Setup Java", "Initialize CodeQL"):
        require(smap.get(name) == "success", f"Kotlin prerequisite did not succeed: {name}")
    for name in ("Retain exact-source raw SARIF", "Fail closed on invalid or High/Critical security evidence"):
        require(smap.get(name) == "skipped", "Kotlin failure was not an early extraction block")
    log = subprocess.check_output(["gh", "api", f"repos/{repo}/actions/jobs/{kid}/logs"])
    require(any(b"[autobuild] Caused by: com.semmle.extractor.java.interceptors."
                b"KotlinInterceptor$KotlinVersionTooRecentError: " + BASELINE_ERROR.encode() in line
                for line in log.splitlines()), "hosted Kotlin 2.5.0 incompatibility was not proven")
    artifacts = gate.gh_json(f"repos/{repo}/actions/runs/{rid}/artifacts?per_page=100")
    require(not any(a.get("name") == f"codeql-{SOURCE}-java-kotlin"
                    for a in artifacts.get("artifacts", []) if isinstance(a, dict)),
            "exact Kotlin SARIF exists; diagnostic exception is not eligible")
    names = gate.verify_artifacts(artifacts, SOURCE, rid, True, languages=("actions",))["actions"]
    for name in names.values():
        matched = [a for a in artifacts["artifacts"] if isinstance(a, dict) and a.get("name") == name]
        require(len(matched) == 1 and (matched[0].get("workflow_run") or {}).get("id") == rid,
                "original Actions artifact provenance is missing")
    with tempfile.TemporaryDirectory(prefix="erdmaid-111-actions-") as temp:
        dest = Path(temp)
        for key in ("source", "sarif"):
            (dest / key).mkdir()
            gate.download(rid, repo, names[key], dest / key)
        gate.verify_manifest(dest / "source", SOURCE, run, "actions")
        actions = check(dest / "sarif", "actions", SOURCE)
    return {"run_id": rid, "event_sha": event, "exact_kotlin_job_id": kid,
            "exact_kotlin_status": "failure", "exact_kotlin_reason": "unsupported-kotlin-2.5.0",
            "actions": actions}


def maybe_verify(gate, sha: str, tag: str, repo: str, workflow_id: int,
                 *, private_proof: str | None = None) -> dict | None:
    # Default path and every other release are unmodified. Activation requires
    # a reviewed protected-main record and a native repository owner's approval.
    if not exact_scope(sha, tag, repo):
        return None
    record_path = ROOT / "approval.json"
    if not record_path.exists():
        return None
    require(record_path.is_file() and not ROOT.is_symlink() and not record_path.is_symlink(),
            "invalid approval record path")
    record = json.loads(record_path.read_text())
    verify_approval(record, repo, gate.gh_json, datetime.now(timezone.utc))
    local = verify_private_bundle(private_proof, gate.git)
    hosted = verify_hosted(record, repo, workflow_id, gate)
    verify_approval(record, repo, gate.gh_json, datetime.now(timezone.utc))
    return {"mode": "owner-approved-local-diagnostic", "candidate_sha": sha,
            "release_tag": tag, "proofset_sha256": PROOFSET_SHA, "approval_comment": record["comment"],
            "local_java_kotlin": local, "hosted": hosted}
