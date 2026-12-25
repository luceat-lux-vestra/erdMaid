# erdMaid — Agent Instructions

## Shared policy reference

The common policy authority is EG-AI-001. For owner-authorized agent work governed by that policy, the approved runtime must resolve and load the verified shared policy revision and applicable shared contracts before consequential work, preserving the selected revision for that work unit. Re-resolve the current authority for a new authorized work unit. If required loading or provenance cannot be verified, stop the governed work rather than infer a policy.

This is a stable policy reference, not a copy of the shared policy. Public contributors prepare contributions using [CONTRIBUTING.md](CONTRIBUTING.md) and the local product, engineering, security and CI obligations below. Review-only tools assess those same target contracts. Neither is the owner-authorized execution runtime or gains authority to manage its checkpoints, mutate managed branches, decide the final merge gate, tag or publish. No private access is required or granted to contribute or review; the authorized maintainer runtime must load the shared policy for those governed actions.

Local adoption lineage: prior policy adoption is recorded in erdMaid issues [#285](https://github.com/luceat-lux-vestra/erdMaid/issues/285), [#269](https://github.com/luceat-lux-vestra/erdMaid/issues/269) and [#259](https://github.com/luceat-lux-vestra/erdMaid/issues/259); the shared-reference transition is owned by [#304](https://github.com/luceat-lux-vestra/erdMaid/issues/304). These historical records do not select the runtime policy revision.

## Repository-local authorities

Read and apply these erdMaid-specific contracts before changing the project:

- [Engineering contract](docs/engineering/engineering-contract.md): architecture, implementation boundaries, test, CI and merge obligations.
- [Product and fidelity contract](docs/product-fidelity-contract.md) and [baseline scenarios](docs/product-baseline-scenarios.yaml): required user-visible behavior and falsification evidence.
- [Dependency update policy](.github/dependency-update-policy.json): supported versions and dependency reproducibility.
- [Marketplace publication](docs/marketplace-publication.md): separate release authority.

These local contracts retain their own product, security, CI and publication obligations. Existing erdMaid implementation is audit input: preserve evidenced fidelity and supported IDEA/DataGrip behavior, not obsolete internals or invented compatibility constraints. Missing material product, host or other target evidence fails closed. Resolve conflicts with the authorized owner and preserve live repository protections. No implicit cross-repository, merge, tag, release or Marketplace publication authority.
