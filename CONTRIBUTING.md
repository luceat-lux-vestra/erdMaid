# Contributing to erdMaid

erdMaid is currently solo-maintained, but changes still follow the same proof obligations as external contributions.

## Before changing code

1. Start from a freshly read `main` SHA and keep the change tied to one owning issue/Track.
2. Read `AGENTS.md` and its repository-local product, security and engineering authorities. Public contributions follow these local rules; owner-governed execution and merge decisions follow the shared reference through the authorized maintainer runtime.
3. Do not widen product, IDE/DataGrip, metadata-fidelity, or distribution claims without evidence.

## Pull requests

Keep one independently reviewable purpose. Record the base SHA, scope/non-goals, automated/manual evidence, and known gaps. CI green is necessary but insufficient: review substantive changes and unresolved defects for correctness, failure/recovery, compatibility, lifecycle, security, and scope. Incremental advisory review is appropriate for small changes; it does not substitute for the maintainer’s required final gate.

Merges are squash-only. Merge-time PR HEAD and fresh `main` are re-read before merge, and merged `main` plus live repository controls are verified afterward when the change affects governance.

## Tests

CI follows a 2-tier model: ordinary ready PRs with a valid non-docs diff take the fast route running `Validation scope`, `Build`, `Test` (`./gradlew --no-daemon check` + Mermaid grammar evidence), `Workflow Static Analysis`, `Dependency submission PR validation`, and `Dependency Review` while skipping `Verify plugin`, `Host API Evidence`, and `Starter E2E`. Documentation-only changes (`CONTRIBUTING.md`, `AGENTS.md`, or Markdown under `docs/**`) also skip `Build` and `Test` runtime work (whereas `README.md` supplies the plugin description and requires `Build` and `Test`). Full qualification (fresh IDEA Host API evidence in `Test`, plus `Verify plugin`, `Host API Evidence` for DataGrip, and `Starter E2E`) runs on protected `main` pushes, manual `workflow_dispatch`, ready PRs labeled `run-full-e2e`, and fail-closed whenever scope checkout/diff fails or is incomplete; draft PRs defer extended host/Starter/Verifier checks. Unrelated PR label events are ignored without overwriting `Merge Gate`. Native caches and independent jobs should reduce feedback time and runner work; do not replay earlier CI.

Use full deterministic output assertions for rendering/identity behavior. Add literal hostile fixtures for sanitization defects. Do not weaken or skip a test to obtain green CI.

The internal `Test` and `Verify plugin` component jobs remain distinct authorities: ordinary `Test` runs `./gradlew --no-daemon check`; on a full-qualification route, `./gradlew --no-daemon check test --rerun` executes the same checks and forces only the Test task to run rather than accepting cached IDEA-home evidence. The same three exact IDEA Host API cases, fresh host files, inventory negative controls and existing `idea-host-api-evidence` artifact are required in `Test`, with an applicable successful receipt enforced by `Merge Gate`. The separate `Host API Evidence` job still verifies both DataGrip versions; `Verify plugin` and `Starter E2E` retain compatibility and real-host runtime proofs. Defects surfaced post-merge on `main` disqualify that revision from release until fixed. Full Qodana runs on weekly/manual protected-main scans and is mandatory for Marketplace Candidate and Release, with a valid SARIF report and zero High/Critical findings; it is not a routine PR job. The required `Merge Gate` fails if any applicable component fails. Run each Gradle validation directly once with `--no-daemon`; preserve its exit status. A failed invocation is not repaired by a log-signature retry. Investigate the whole failure set before remediation.


## Repository automation

Research, experiment, and temporary workflows should stay off protected default branch where practical. If an exceptional ephemeral workflow must land in `.github/workflows` on the default branch, filenames beginning with `research-`, `temporary-`, `tmp-`, or `experiment-` must declare non-empty `# lifecycle-owner:` and `# lifecycle-retire:` header metadata. The owner identifies the issue/authority responsible for the workflow; the retirement field states the concrete condition for deletion or consolidation. Historical Actions runs/artifacts are not automatically evidence. Preserve them when a concrete issue, PR, R2A campaign, security/release decision, benchmark, or migration record consumes them as immutable proof. Orphaned temporary/research/one-off history with no such consumer may be deleted after exact workflow-ID/path/run-count validation; never delete evidence-bearing history solely for sidebar cosmetics. Old run history is not a reason to keep or recreate obsolete workflow source.

Routine workflow static analysis scans the real workflows with actionlint and zizmor, including the custom local-workflow normalization contract. Qualify changed scanner versions or invocation with deliberately invalid inputs and expected diagnostics in the change's review evidence; do not repeat generic scanner smoke fixtures on every PR.

Validation workflows are read-only. Dedicated metadata automation may only mutate issue/PR labels with narrowly scoped permissions and trusted default-branch configuration; it must never execute untrusted PR-head code. The protected-main Gradle Dependency Submission publisher is validated separately on PRs through the same pinned runtime in non-submitting `generate-and-upload` mode; PR dependency graphs have read-only authority and cannot become production submission evidence. Marketplace/GitHub Release mutation is isolated to the release-event-only `Marketplace Release` workflow, which executes an immutable reviewed tag, uses the `jetbrains-marketplace` environment, and is never reachable from pull-request or ordinary main validation.

Issue metadata automation owns only explicit repository title protocol. `bug|fix` maps to `type:bug`, `feat|feature` maps to `type:feature`, and repository/maintenance prefixes including `task|track|epic|build|ci|test|refactor|chore|perf|release|docs|security|audit|design|architecture|maintenance|hardening|governance` map to `type:maintenance`. Titles outside that protocol are left unchanged; issue body text and area ownership are never inferred heuristically.

Use native mergeability, required checks, review and readable live branch rules for ordinary PRs. At initial adoption, a settings or trust boundary change, relevant drift, incident recovery or an explicit release or external obligation, verify every affected control. Request targeted administrator evidence only where ordinary access is insufficient. Missing evidence remains unverified. Material drift or missing required evidence blocks the affected operation. Unrelated hidden fields do not block ordinary PRs. The scheduled drift audit is retired. Privileged no-bypass acceptance remains tracked in #262.
