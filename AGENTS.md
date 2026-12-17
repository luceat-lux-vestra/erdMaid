# erdMaid — Agent Instructions

Read and apply these repository-local authorities before working:

- [Portable AI-assisted execution governance](docs/engineering/agent-execution-policy.md): EG-AI-001 (v2) — 3-layer model, authorization, bounded work units, review isolation, replacement-first design, native CI observation, and anti-hardcoding.
- [Agent recovery](docs/engineering/agent-recovery.md): one durable checkpoint, mutation recovery and concurrent-update safety.
- [Engineering contract](docs/engineering/engineering-contract.md): architecture, implementation boundaries, test, CI and merge obligations.
- [Product and fidelity contract](docs/product-fidelity-contract.md) and [baseline scenarios](docs/product-baseline-scenarios.yaml): required user-visible behavior and falsification evidence.
- [Marketplace publication](docs/marketplace-publication.md): separate release authority.

EG-AI-001 owns the shared execution lifecycle; recovery owns its durable
state protocol. Engineering, product, dependency and publication policies own
their specific desired state and evidence gates, not an alternate execution or
checkpoint procedure. Resolve material conflicts before consequential work.
Existing
implementation, configuration, tests and historical decisions are audit
inputs. Establish the authorized desired state and replace obsolete or
conflicting structures directly; verify actual product/security/external
obligations, not legacy internals. Do not invent compatibility constraints.
Missing material evidence fails closed. No implicit cross-repository,
merge, tag, release or Marketplace publication authority.
