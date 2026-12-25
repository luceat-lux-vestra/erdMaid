# erdMaid — Agent Instructions

## Shared policy reference

The common policy authority is EG-AI-001. For owner-authorized agent work governed by that policy, the approved runtime must resolve and load the verified shared policy revision and applicable shared contracts before consequential work, preserving the selected revision for that work unit. Re-resolve the current authority for a new authorized work unit. If required loading or provenance cannot be verified, stop the governed work rather than infer a policy.

This is a stable policy reference, not a copy of the shared policy. Public contributors and review-only tools use the repository-local guidance below; no additional private access is required or granted.

## Repository-local authorities

Read and apply these erdMaid-specific contracts before changing the project:

- [Engineering contract](docs/engineering/engineering-contract.md): architecture, implementation boundaries, test, CI and merge obligations.
- [Product and fidelity contract](docs/product-fidelity-contract.md) and [baseline scenarios](docs/product-baseline-scenarios.yaml): required user-visible behavior and falsification evidence.
- [Dependency update policy](.github/dependency-update-policy.json): supported versions and dependency reproducibility.
- [Marketplace publication](docs/marketplace-publication.md): separate release authority.

These local contracts retain their own product, security, CI and publication obligations. Resolve conflicts with the authorized owner and preserve live repository protections. No implicit cross-repository, merge, tag, release or Marketplace publication authority.
