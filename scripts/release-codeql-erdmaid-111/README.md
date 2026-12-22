# erdMaid 1.1.1: one-release diagnostic-alternative record

This directory contains no proof payload; only the scoped owner approval record
(`approval.json`, refs #297) is stored here. Without a valid, unexpired owner
approval comment matching `approval.json` and the protected environment secret,
there is no alternate release path. The default exact-source gate still runs for
every release event and every other tag, and this record cannot alter any CodeQL
check.

## Evidence and decision

- Applies only to `luceat-lux-vestra/erdMaid` tag `v1.1.1`, source
  `265f7368ba5d5951d5b52ff2301fd07b4d3d1cce`,
  tree `f7b49bcd02d31d67e97f6f76c2266d57041c8f0d`.
- Exact local Kotlin 2.5.0 CodeQL extraction failed, exit 2, no SARIF.
  The separately traced Kotlin 2.4.21 run used CodeQL 2.27.7 and the official
  Java query suite. The compiler-pin diff is the only change. Successful
  Kotlin compilations cover the exact 15 production source paths. Existing
  verifier accepted the original 76-rule SARIF, with 0 findings.
- Current native workflow must have a successful, independently verified
  GitHub Actions lane for the same protected candidate. The original hosted
  Kotlin lane must still show failure specifically at the unsupported
  Kotlin 2.5.0 extraction. It is not marked passing or treated as a security
  verdict for Kotlin 2.5.0.
- The owner decision is bound to the exact exception and evidence. A review
  of the policy code is not itself an approval. Qodana, signing, attestation
  and Marketplace protections are not changed.

## Before activating

1. Review and land the policy code separately. Do not tag that policy commit
   as a substitute for the already inspected source.
2. Check for an existing first-attempt exact source run. If absent, the
   authorized operator can dispatch **once** on protected main, using Actions
   write authorization; this is a scan, not a publish:

   ```sh
   gh workflow run codeql.yml --repo luceat-lux-vestra/erdMaid --ref main \
     -f candidate_sha=265f7368ba5d5951d5b52ff2301fd07b4d3d1cce
   ```

   An unrelated failure, absent/expired Actions artifact, ambiguous attempt,
   or unavailable proof blocks the alternative.
3. Before any secret is stored, configure the dedicated
   `erdmaid-111-codeql-evidence` GitHub environment with selected deployment
   branch **main** only (no tags), a required reviewer, and no administrator
   protection bypass. The environment does not hold publication credentials.
   Only after that protection and owner authorization for the transfer, store
   the verified 27,520-character canonical Base64 value as the environment
   secret `ERDMAID_111_LOCAL_CODEQL_PROOF_B64`. Do not store it as a repository
   or organization secret or pass it via workflow inputs, CLI arguments,
   a repository file, or an artifact. Only the local-proof step exposes the
   secret; the verifier consumes it before invoking Git or GitHub, validates
   the pinned ZIP and eight members in a private temporary directory and
   reports only the verdict. No proof payload is included.
4. Only after original evidence is safely available to the verifier, create
   an approval record in this directory through protected review. Its
   exact keys are `schema` (1), positive `issue`, `comment`, `hosted_run`
   IDs, and `expires_at` (UTC second precision). The native repository owner
   approves with a fresh, unedited comment containing the exact statement
   from `approval_text(record)`. The one-release window is at most seven
   days, with an absolute end at 2026-12-29 00:00 UTC. No comment is posted by
   this verifier. Locking this code or the approval to a reviewed protected
   ref is essential; do not make those files ordinary dispatch inputs.
5. When the exact stable GitHub Release already exists, the authorized
   operator can choose `use_v111_local_codeql` in the existing Marketplace
   Release workflow, only on protected `main` and only for the first attempt
   and tag `v1.1.1`. This is the ordinary publish workflow, not a dry run:
   after CodeQL verification, exact Qodana and the existing protected
   signing/publication checks still apply. The publish job reads the exact
   owner comment again before locking the publication identity and immediately
   before invoking the Marketplace publish task. A deleted, edited, invalid or
   unavailable approval, or insufficient remaining publication window, stops
   the workflow; an already-uploaded pending identity retains its existing
   manual-recovery requirement. The default release-event and
   ordinary manual paths continue to require the full native CodeQL gate.
   An explicit exception request cannot reload the default gate or dispatch
   a different scan when its private or hosted evidence is unavailable.
   Remove the secret and the one-off record after the operation.

## Verification

The normal preflight self-test also runs the isolated decision and transport
checks. A local fixture may independently verify the archived original bytes;
that does not run hosted CodeQL or authorize publication. The existing
exact hosted Actions SARIF and unsupported-Kotlin failure requirements still
apply, separately from this private transport.
