# Build Status

- Version: `0.2.3`
- Stage: core model participation
- Author: shiyi / 18384198104
- Branch: `codex/initial-build`
- Base: `6d0732417d2da3a99f797ac51658cd72b5c9a61f`

## Implemented in 0.2.3

- **Formal path is model-only:** the rules compiler remains a preview and validator but cannot save a
  version or export; those entry points return `409` with a direct route to the AI assistant.
- **Two valid model drafts stay distinct:** separate synthetic model plans produce different saved
  overviews, and both export as `generation_mode=model`.
- **No silent rule success:** the workbench labels every pre-model view as a non-saveable rules preview;
  formal export links appear only after a model version is saved.

## Implemented in 0.2.2

- **SL-R2a lease expiry:** task trace updates and terminal writes require a strictly unexpired lease;
  recovery uses `<= now`; normal task reads sweep expired running tasks to `partial`.
- **SL-R4a source coverage:** interfaces require refs; every entity field requires a non-empty source;
  interface/field/judgment/explanation omissions cannot reach ready.
- **No fabricated repair:** model/user fields that already exist but lack sources stay missing; only
  fields newly added by confirmed answers receive answer-backed sources.

## Implemented in 0.2.1

- **SL-R1 configuration/confirmation:** each model call re-reads the same generation; delete/recreate
  cannot reuse a pending confirmation; requirement/answer/version content fingerprints bind the scope;
  tools and initial messages only use the confirmed snapshot.
- **SL-R2 execution gates:** atomic claim, token/lease, cancel-wins terminal state, stale-run recovery,
  and one-transaction idempotent save.
- **SL-R3 contract:** global/conditional required fields and global/conditional unique keys remain
  distinct; save recomputes completeness and checks from current content.
- **SL-R4 sources:** confirmed source index, reference resolution for findings/explanations/fields/
  interfaces/scenarios/sources, and observations marked sent only on the next actual request.
- **SL-R5 HTTP/evidence:** redirect refusal with zero target requests and no Authorization forwarding;
  browser evidence measures redirect-target hits and key visibility.
- **SL-R6 engineering:** `AGENTS.md`, `docs/PRODUCT_STANDARD.md`, and `StorePort`; `app` uses the Protocol.
- **0.2.0 capabilities retained:** three-column UI, four model capabilities, base pages, SQLAlchemy 2 +
  Alembic with legacy migration, Markdown/JSON export, and version comparison.

## Verification contract

The report outside the repository records the exact same-SHA CI run, JUnit counts, artifacts, and
screenshot checks. This file intentionally does not claim a CI result before that run exists.

## Known boundaries

- No real provider key or real model quality/latency/cost is tested. CI uses a local synthetic endpoint.
- Single-user local product: no login, tenant isolation, team roles, payment, or hosted concurrency.
- The compiler and validator are heuristic; they improve traceability, not semantic completeness proof.
- The sample is a local fixture, not real user adoption or commercial acceptance.
