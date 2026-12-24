# erdMaid - Mermaid ERD Export for Database Tables

[![GitHub Stars](https://img.shields.io/github/stars/luceat-lux-vestra/erdMaid?style=flat&label=Stars)](https://www.star-history.com/?repos=luceat-lux-vestra%2FerdMaid&type=date)
[![Build](https://github.com/luceat-lux-vestra/erdMaid/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/luceat-lux-vestra/erdMaid/actions/workflows/build.yml)
[![Marketplace Version](https://img.shields.io/jetbrains/plugin/v/com.algorist.erdmaid)](https://plugins.jetbrains.com/plugin/index?xmlId=com.algorist.erdmaid)
[![Downloads](https://img.shields.io/jetbrains/plugin/d/com.algorist.erdmaid)](https://plugins.jetbrains.com/plugin/index?xmlId=com.algorist.erdmaid)
[![License](https://img.shields.io/github/license/luceat-lux-vestra/erdMaid)](LICENSE)

erdMaid exports database-table metadata from the IntelliJ Database tool window as Mermaid `erDiagram` text.

![Mermaid source beside the rendered four-table commerce ERD in DataGrip](docs/media/erdmaid-1.1.2/erdmaid-source-and-preview.png)

*Actual erdMaid v1.1.2 output in a DataGrip Markdown editor and its rendered Mermaid preview. The demonstration uses a synthetic four-table H2 commerce schema with three foreign-key relationships.*

## What it does

- Exports the schema-level `Tables` node or individual physical tables selected beneath it.
- Supports tables across schemas/catalogs when they belong to one datasource/origin.
- Preserves authoritative column order, canonical table/column identity, PK/FK mappings, relation provenance, available type details, and comments.
- Renders readable original SQL column/type names (for example `BIGINT customer_id`, `VARCHAR(255) name`) rather than opaque attribute tokens, using Mermaid-safe quoting when needed.
- Derives relationship multiplicity only from explicit uniqueness/nullability/referential-integrity evidence.
- Fails closed when required identity, relation, cardinality, selection, or metadata evidence is unavailable instead of fabricating a plausible diagram.
- Serializes deterministic Mermaid text with context-specific encoding and copies it to the clipboard only after a complete successful export.
- Cancellation, degraded/unsupported input, platform failure, disposal/invalidation, or stale completion does not publish.

The authoritative product and fidelity rules are in
[`docs/product-fidelity-contract.md`](docs/product-fidelity-contract.md).

<!-- Plugin description -->
erdMaid is a Mermaid ERD export plugin for the IntelliJ Database tool window.

It is designed for developers who want to turn selected database tables into deterministic Mermaid `erDiagram` syntax without manually rewriting table metadata.

Key behavior:

- Export a schema's `Tables` node or one or more physical tables from the Database tool window.
- Preserve database metadata order and exact canonical identity before rendering.
- Include PK/FK metadata, available type details and comments, and distinguish physical from IDE virtual relation provenance.
- Derive Mermaid cardinality only when the maintained metadata evidence proves it; an unknown required cardinality fails closed and is not replaced with a default marker.
- Encode database-controlled text for its exact Mermaid grammar context.
- Copy to the clipboard only after a complete successful export.

Typical workflow:

1. In the Database tool window, expand a schema and open its `Tables` node.
2. Select the `Tables` node to export every represented table, or select one or more individual physical tables.
3. Right-click and choose `Export as Mermaid ERD (erdMaid)`.
4. Paste the generated Mermaid text into Markdown, docs, or another Mermaid-enabled editor.

Output details:

- Entity IDs use readable ASCII schema/table stems where available and disambiguate duplicates within the export. Display labels keep readable Unicode and encode characters that cannot be used literally in an identifier component (for example, a literal dot becomes `~u002E~`).
- Table comments are emitted as `%%` Mermaid comments.
- Column lines follow `type name [PK] ["comment"]`.
- Type names and optional size/precision/scale details are normalized only at the renderer boundary.
- Relationships preserve ordered FK mappings and provenance labels.
- Mermaid relationship end markers are compiled from proven multiplicity bounds. Unknown required bounds produce a degraded unpublished result rather than a guessed edge.
- Identifying and non-identifying relationships use Mermaid's `--` and `..` connectors when that semantic fact is established.

The **IntelliJ IDEA Ultimate 2026.3 / `IU-263.7307.200`** release is the maintained compile/test SDK, exact DatabaseTools Host API Inventory target, and a Plugin Verifier-compatible binary target (issue #228). These evidence classes are distinct; earlier maintained evidence remains:

- IntelliJ IDEA Ultimate 2026.2.0.1 / `IU-262.8665.337`: historical compile/test runtime and exact DatabaseTools Host API Inventory.
- IntelliJ IDEA Ultimate 2026.2.2 / `IU-262.10315.125`: Plugin Verifier binary compatibility only; full runtime/Host API Inventory is unverified.
- DataGrip 2026.2.5 / `DB-262.10315.132`: retained standalone Plugin Verifier binary compatibility and exact DatabaseTools Host API Inventory; live GUI/database-tool-window integration runtime is unverified.
- DataGrip 2026.3 / `DB-263.7307.216`: native IJPGP Plugin Verifier, checksum/identity-validated DatabaseTools Host API Inventory, and automated real-process Database Explorer export E2E PASS (#241). The separate manual live-runtime acceptance protocol remains unexecuted/waived for the 1.1.0 release and is not inferred from automation.

A database connection whose required table metadata is available in the Database tool window is required. No broader IntelliJ/DataGrip product or version support is implied by plugin descriptor load eligibility.

Notes:

- `classDiagram` is intentionally not supported.
- Views and other non-table objects are unsupported export targets.
- Cross-datasource and mixed supported/unsupported selections fail closed instead of being silently filtered.
<!-- Plugin description end -->

## Usage

1. Open the Database tool window in a maintained IntelliJ IDEA Ultimate or DataGrip target.
2. Expand a schema and open its `Tables` node.
3. Select the node itself or one or more physical tables.
4. Right-click and choose `Export as Mermaid ERD (erdMaid)`.
5. Paste the generated Mermaid text where needed.

![Five observed DataGrip UI states: table selection, erdMaid export action, clipboard confirmation, pasted Mermaid source and preview](docs/media/erdmaid-1.1.2/erdmaid-demo.gif)

*Step-by-step animation assembled from authentic UI captures of the released v1.1.2 plugin in DataGrip 2026.3.2 (`DB-263.9005.88`). This demonstration invokes the export via Find Action, then pastes the result into Markdown. It is not a continuous real-time screen recording or a broader compatibility claim.*

A single export may span multiple schemas/catalogs only within one datasource/origin. Cross-datasource selections, views, and mixed table/non-table selections are unsupported and do not mutate the clipboard.

## Architecture

The maintained export path is:

`Database tool-window selection -> immutable SchemaSnapshot -> pure semantic graph -> pure Mermaid serializer -> typed outcome -> guarded UI publication`

The JetBrains host shell owns selection, DatabaseTools access, lifecycle/cancellation, freshness validation, and clipboard/notification publication. The functional core owns canonical snapshot values, relation semantics, multiplicity evidence, deterministic ordering, and Mermaid rendering. Live JetBrains objects do not cross into the core/renderer pipeline.

The removed synchronous legacy generator/resolver/sanitizer path is not a compatibility authority and is not used by production export.

## Output and fidelity

- Canonical database identity is kept separate from rendered Mermaid identifiers/aliases.
- Same authoritative snapshot plus the same options produces byte-identical output.
- Physical and IDE virtual relation provenance are kept distinct.
- A known relation is serialized only when every Mermaid-required semantic fact is available.
- Physical FK optionality/maximum bounds are derived from maintained nullability/uniqueness evidence where that evidence is sufficient.
- IDE virtual relation facts do not by themselves prove referential integrity. If the required cardinality remains unavailable, the export is degraded and unpublished.
- Mermaid 11.17.2 grammar acceptance for generated syntax is checked in CI against the exact pinned package/integrity and production-bound fixtures.

## Maintained compatibility evidence

Evidence classes are deliberately separate. A PASS in one class does not imply the others.

| Evidence class | Host | Exact version/build | What it proves |
| --- | --- | --- | --- |
| Compile + automated test runtime | IntelliJ IDEA Ultimate | 2026.3 / `IU-263.7307.200` | Plugin compilation and repository automated tests on the current SDK. |
| Automated real-process Database Tools export E2E | IntelliJ IDEA Ultimate | 2026.3 / `IU-263.7307.200` | #239 exercises the packaged plugin against real H2/SQLite datasources through the Database tool-window UI/clipboard boundary; this does not substitute for the separate manual acceptance protocol. |
| Exact DatabaseTools Host API Inventory | IntelliJ IDEA Ultimate | 2026.3 / `IU-263.7307.200` | The reviewed DatabaseTools classes/symbols and selection boundary are present for this exact binary. |
| Plugin Verifier binary compatibility | IntelliJ IDEA Ultimate | 2026.3 / `IU-263.7307.200` | Packaged-plugin binary compatibility for the current SDK. |
| Plugin Verifier binary compatibility | IntelliJ IDEA Ultimate | 2026.2.2 / `IU-262.10315.125` | Packaged-plugin backward binary compatibility only for this exact 262 target. |
| Plugin Verifier binary compatibility | DataGrip | 2026.2.5 / `DB-262.10315.132` | Retained standalone packaged-plugin binary compatibility for this exact target. |
| Plugin Verifier binary compatibility | DataGrip | 2026.3 / `DB-263.7307.216` | Native IJPGP compatibility gate added in #230; acceptance is conditional on the exact-HEAD required Verify plugin job. |
| Automated real-process Database Tools export E2E | DataGrip | 2026.3 / `DB-263.7307.216` | #241 exercises the packaged plugin against real H2/SQLite datasources through the Database Explorer UI/clipboard boundary; this does not substitute for the separate manual acceptance protocol. |
| Exact DatabaseTools Host API Inventory | DataGrip | 2026.3 / `DB-263.7307.216` | Independent checksum/product-info-validated exact-binary inventory gate added in #230. |
| Exact DatabaseTools Host API Inventory | DataGrip | 2026.2.5 / `DB-262.10315.132` | Reviewed relation/FK DatabaseTools binary surface for this exact target. |

IntelliJ IDEA Ultimate 2026.2.0.1 / `IU-262.8665.337` retains historical compile/test and exact host API inventory evidence; it is no longer the current test SDK. The repository does **not** claim a manual live GUI/database-tool-window acceptance PASS for DataGrip 2026.2.5 or 2026.3. DataGrip 2026.3 does have automated real-process E2E evidence (#241); DataGrip 2026.2.5 does not. The repository also does not claim a full Host API Inventory for IntelliJ IDEA Ultimate 2026.2.2. Manual acceptance and other missing evidence classes remain unverified rather than being inferred from Plugin Verifier or automation.

The packaged plugin descriptor declares `since-build="262"` and no `until-build`. That controls load eligibility only. It does not establish maintained support for every 262 patch, later platform line, or other IntelliJ-based product.

## Installation

Install erdMaid from [JetBrains Marketplace](https://plugins.jetbrains.com/plugin/index?xmlId=com.algorist.erdmaid):

- <kbd>Settings/Preferences</kbd> > <kbd>Plugins</kbd> > <kbd>Marketplace</kbd>
- Search for `erdMaid`
- Click <kbd>Install</kbd>

For local development builds, install the generated ZIP from `build/distributions`.

## Development

- Build: `./gradlew build`
- Tests: `./gradlew check`
- Plugin compatibility: `./gradlew verifyPlugin` plus the repository's pinned DataGrip verifier gate.
- Development builds use a timestamp-based plugin version by default.
- Production publication uses stable SemVer from a protected `vMAJOR.MINOR.PATCH` GitHub Release tag; `release.yml` derives the effective version from that tag, passes it through `-PbuildVersion=x.y.z`, and validates source/artifact identity before publication.
- CI resolves the latest Java LTS major at execution; setup-java selects the newest Zulu patch. For local builds, `selected_java="$(python3 scripts/select-java-lts.py)" && JAVA_HOME="$selected_java" ./gradlew --no-daemon check` selects a matching installed latest Temurin patch, failing closed if missing. The supported IntelliJ 2026.2/2026.3 consumer bytecode/API target remains independent.
- Product/fidelity authority: [`docs/product-fidelity-contract.md`](docs/product-fidelity-contract.md).
- Architecture-neutral falsification scenarios: [`docs/product-baseline-scenarios.yaml`](docs/product-baseline-scenarios.yaml).
- Mermaid grammar evidence: [`docs/mermaid-grammar-evidence.md`](docs/mermaid-grammar-evidence.md).
- Live-runtime acceptance protocol: [`docs/live-runtime-acceptance.md`](docs/live-runtime-acceptance.md).
- Marketplace publication/recovery authority: [`docs/marketplace-publication.md`](docs/marketplace-publication.md).
- Historical hardening reassessment: [`docs/hardening-reassessment-2026-09.md`](docs/hardening-reassessment-2026-09.md).

## License

Copyright 2026 luceat-lux-vestra.

erdMaid is licensed under the [Apache License 2.0](LICENSE).

## Notes

- `classDiagram` is intentionally unsupported.
- Views and other non-table objects are unsupported export targets.
- Wider descriptor compatibility is not a maintained support claim.
