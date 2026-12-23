# JetBrains Marketplace publication

This document is the distribution authority for erdMaid's public JetBrains Marketplace channel.

## Current state

- plugin ID: `com.algorist.erdmaid`;
- public Marketplace listing: existing and approved;
- first public version: `1.0.0`;
- license: Apache-2.0;
- source: `https://github.com/luceat-lux-vestra/erdMaid`;
- production channel: default / Stable.

The historical first-upload bootstrap is complete. Repository automation may publish updates, but only
through the release-only authority defined below.

## Publication authorities

There are two deliberately separate workflows.

### Marketplace Candidate

`.github/workflows/marketplace-candidate.yml` remains a read-only, manually dispatched staging and
diagnostic path. It:

- runs only from exact `main`;
- accepts an explicit stable SemVer;
- requires the shared full Qodana preflight against the exact main SHA, then builds, tests, verifies IDEA/DataGrip compatibility, and inspects the ZIP;
- has no Marketplace token or signing secrets;
- never invokes `publishPlugin`, `signPlugin`, or `verifyPluginSignature`;
- emits `publicationMode=candidate-only`, `authorSigned=false`, and
  `authorSigningDisposition=required-for-automated-release`.

A green candidate is evidence only. It is not production publication authority.

### Marketplace Release

`.github/workflows/release.yml` is the only automated production publication authority.

Normal publication is triggered by a published GitHub Release whose tag is stable `vMAJOR.MINOR.PATCH`.
For recovery of an already-published GitHub Release after a fail-closed workflow defect, the same
protected-main workflow also exposes an explicit `workflow_dispatch` input containing that existing
stable release tag. Recovery does not create, move, or replace a tag and must pass the same release
identity, reviewed-main ancestry, CodeQL, Qodana, rebuild/verifier, signing, publication-lock, and Marketplace
checks as the normal release event. The effective plugin version is the tag with the leading `v`
removed.

**Scoped one-release CodeQL exception (`v1.1.1` only):** Because hosted CodeQL `2.27.7` does not yet
extract Kotlin `2.5.0` (run `50902166162`), `release.yml` temporarily accepts an explicit
first-attempt protected-`main` `workflow_dispatch` with `release_tag=v1.1.1` and
`use_v111_local_codeql=true` for exact commit `265f7368ba5d5951d5b52ff2301fd07b4d3d1cce` (tree
`f7b49bcd02d31d67e97f6f76c2266d57041c8f0d`). Activation requires the protected
`erdmaid-111-codeql-evidence` environment secret, the reviewed owner approval record in
`scripts/release-codeql-erdmaid-111/approval.json` (issue `#297`, expires `2026-12-28T23:59:59Z`),
and verified hosted `CodeQL (actions)` evidence alongside the local Kotlin `2.4.21` CodeQL `2.27.7`
SARIF verdict. The default `release: released` path, all other tags, and Qodana/verifier/signing/attestation
gates remain unchanged. Remove this exception, its helper, and the `#296` diagnostic immediately after
`v1.1.1` publication.

### CodeQL and Qodana execution cadence and release preflight

Routine PR and `main` push CodeQL scans remain disabled. Full Actions and Java/Kotlin
CodeQL scans continue on Wednesday's scheduled protected-main run and through
`workflow_dispatch` with an **exact 40-character commit SHA from protected-main
history**, including trusted historical release-tag commits. The maintenance JDK resolves from live official Adoptium LTS metadata once
at the active workflow revision; setup-java selects the latest Zulu patch.
No static selector or historical numeric fallback is required. The analyzed
or released source SHA, ancestry, scan and publication gates are unchanged.
Regular required PR
Build/Test/IDEA+DataGrip/Workflow Static Analysis/Dependency Review gates are unchanged.

A new managed Marketplace publication uses a **separate, nonpublishing**
`codeql_preflight` job before its credentialed `publish` job:

1. Resolve the release tag's exact commit and confirm its immutable remote tag,
   stable version and current protected-main ancestry. The candidate's source
   checkout SHA is independent of the dispatch workflow's own event SHA.
2. Skip a new scan only if a completed-publication identity is present; the
   downstream publication job still independently verifies that recovery identity,
   the existing signed asset digest and publication state before no-op.
3. For a new publication, reuse a trustworthy, successful exact-source-SHA
   weekly/manual CodeQL run if all language jobs and original unexpired SARIF
   artifacts pass fresh verification. Modern runs must also carry per-language
   `source-identity.json` with checkout/event/run/attempt/language identity.
4. If no eligible evidence exists, join a matching in-progress trusted run or
   automatically dispatch one exact-source scan from protected `main` and wait
   for bounded completion. Failed, timed-out, ambiguous or unverified executions
   fail closed instead of retrying indefinitely.
5. Inspect the original language SARIF, successful invocations, loaded query packs,
   actual extracted Actions/Kotlin source diagnostics and High/Critical findings.
   Reject missing/corrupt/expired evidence or any High/Critical result. Recheck
   tag identity and main ancestry before authorizing downstream publication.

The CodeQL preflight job holds `contents:read` and `actions:write` only to inspect
and dispatch that scanner, not signing or publication credentials. The publishing
job retains Marketplace signing/publishing authority without `actions:write`.

Routine PR Qodana is disabled. The existing weekly/manual Qodana Full Scan and
both Marketplace workflows use a single reusable, read-only `qodana-scan.yml`
implementation with the existing native JVM Community configuration and forwarded
Java LTS. The release preflight scans the exact commit selected by CodeQL;
Marketplace Candidate scans the exact main event SHA. The pinned Qodana action
receives the selected candidate SHA as QODANA_REVISION, including recovery
from a newer main event. Missing, malformed or
High/Critical SARIF, failed execution, missing retained SARIF/provenance, or a
mismatched source SHA blocks the downstream job. Both consumers compare the
successful scanner output to their checkout before build/signing/publication.
The scanner holds no Marketplace or signing secrets. It does not restore PR
inspection or introduce a new recurring trigger. Each Marketplace invocation
runs a fresh full Qodana scan, including an already-completed recovery check;
no cross-run evidence replay or lookup is needed for this boundary.

The Qodana SARIF evidence gate requires self-contained nonblank message text for
results and both execution/configuration notification arrays, and rejects error
notifications. An omitted notification level is accepted as the SARIF default
warning only without a descriptor or notification configuration overrides.
Descriptor-dependent omitted severity is rejected rather than guessed.
Notification configuration overrides must be an array of configuration and
descriptor objects with recognized explicit levels, even without notifications.
General SARIF ID-only messages require descriptor or component
resolution outside this bounded verifier; they are rejected rather than assumed
valid. Verify compatibility with actual scanner output before publication.

**Exposure trade-off:** vulnerabilities can remain undiscovered after a merge until
the next scheduled/manual scan or first release preflight. For operational
predictability, run nonpublishing manual CodeQL and Qodana scans on the intended exact source
before publishing a GitHub Release where possible; automatic preflight provides
a fallback rather than an exemption from complete evidence.

**Authority limit:** `release: released` is triggered only after the GitHub Release
is visible publicly. The preflight cannot stop direct owner/admin GitHub Release
creation, out-of-band Marketplace uploads, or a hypothetical historical workflow
version that predates this gate. For historical tags, ensure the active trusted
default-branch release workflow actually includes this preflight. The managed
Marketplace publishing path is gated, not GitHub Release visibility.

For a new publication the workflow, in order:

1. completes the separate nonpublishing release-source/CodeQL and Qodana preflights and checks recovery classification;
2. reproves release/tag identity, reviewed-main ancestry and no conflicting pending/completed publication identity;
3. rebuilds the exact tagged source with the exact SemVer;
4. runs the repository test gate and IDEA/DataGrip verifier gates;
5. inspects the unsigned candidate identity and packaged license;
6. requires all Marketplace/signing credentials before any signing or publication mutation;
7. author-signs the exact ZIP;
8. runs `verifyPluginSignature`;
9. captures one exact `*-signed.zip` and SHA-256;
10. creates a GitHub build-provenance attestation for that signed ZIP;
11. uploads a pending publication-identity lock to the GitHub Release;
12. invokes `publishPlugin -x signPlugin`, so the already-verified signed artifact is not re-signed;
13. rechecks the signed SHA-256 after Marketplace publication;
14. uploads the same signed ZIP as the GitHub Release asset;
15. uploads a completed publication identity.

Ordinary PR/main workflows have no Marketplace or signing credentials and cannot publish.

The release's optional local-proof job is expected to be skipped for normal native CodeQL use.
A requested proof must succeed; all other optional-job results are rejected. Qodana and the
publisher explicitly require success of each direct mandatory prerequisite (including the
Java LTS resolver), without treating a skipped mandatory job as success. The nonprivileged
Marketplace Release Gate checks every prerequisite and the publisher's terminal
`published` or `verified-existing` disposition; skipped publication never constitutes success.
The latter disposition requires the existing publication identity and signed asset validation.
These workflow changes affect future reviewed release definitions, not historical immutable tags.

## Release environment and secrets

The release job uses the GitHub environment `jetbrains-marketplace`. That environment must contain:

- `PUBLISH_TOKEN` — JetBrains Marketplace publication token;
- `CERTIFICATE_CHAIN` — author-signing certificate chain;
- `PRIVATE_KEY` — author-signing private key;
- `PRIVATE_KEY_PASSWORD` — private-key password.

The private key and password are release-only secrets. They must not be copied into repository files,
PR workflows, logs, artifacts, issue comments, or local fixtures.

Key lifecycle:

- custody: GitHub environment secret storage plus the owner's offline backup;
- rotation: create a new signing identity deliberately, update all four release secrets atomically,
  then prove signature verification before publishing;
- revocation/compromise: stop releases, revoke/replace the affected identity where supported, rotate
  secrets, and use a new plugin version rather than rewriting an already published artifact;
- loss: do not bypass signing. Recover from the offline backup or establish a replacement signing
  identity before the next release.

## Tag governance

The live repository now has an active `publication tags` ruleset scoped to `refs/tags/v*` that blocks
update and deletion with no bypass actors. New release-tag creation remains allowed. This live rule
must remain part of the publication contract. A release workflow run also checks that the tag resolves
to reviewed `main`, but that runtime ancestry check is not a substitute for tag immutability.

## Recovery

The workflow intentionally distinguishes three states:

- no identity: a new publication may proceed;
- `erdmaid-release-identity.json` only: publication is ambiguous/pending and automatic rerun stops;
- `erdmaid-release-published.json`: rerun is a verified no-op only after the recorded signed
  GitHub Release asset digest is revalidated.

If a release workflow fails before any pending identity is created, use the protected-main explicit recovery dispatch with the unchanged existing release tag after the workflow defect is reviewed and fixed; do not rerun a historical workflow definition blindly.

A pending identity may mean Marketplace publication succeeded before a later workflow step failed.
Do not rerun or republish blindly. Check Marketplace version state and the GitHub Release assets
authoritatively. If the Marketplace version exists, complete/reconcile the GitHub evidence without
re-uploading the same Marketplace version. If publication did not occur, determine why before any
new attempt. Never move/reuse the existing tag to different source.

## Release procedure

1. choose the next stable SemVer greater than the current Marketplace version;
2. require the target commit to be reviewed and present on `main`;
3. dispatch and verify nonpublishing CodeQL and Qodana scans of the exact protected-main source SHA where possible; mandatory automatic Qodana still runs before managed Marketplace publication;
4. complete an authorized live readback of the applicable `main` and `publication tags` rulesets, confirming active enforcement and explicit empty `bypass_actors` lists; missing or redacted fields are unverified and block release preflight;
5. create protected tag `vMAJOR.MINOR.PATCH` on that exact commit and publish its GitHub Release only after checking the current release-workflow authority;
6. the Marketplace Release workflow performs the exact-SHA CodeQL reuse-or-auto-scan preflight and required full Qodana preflight, then signed automated publication;
7. verify the Marketplace update and the GitHub Release signed asset after the workflow completes.

Do not manufacture a production release solely as CI evidence.
