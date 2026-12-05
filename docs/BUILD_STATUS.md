# Build Status

- Version: `0.2.0`
- Stage: SL1—SL3 review candidate
- Author: shiyi / 18384198104
- Branch: `codex/initial-build`
- Base: `647c241350fd42cba7b3f9036b4c0890d78dcea6`

## Implemented in 0.2.0

- **SL1 AI capabilities:** BYOK settings with encrypted local Key; explicit preview/confirm; model
  judgment, explanation, draft generation, bounded tool planning; task statuses for awaiting
  confirmation, running, succeeded, partial, failed, cancelled, and saved.
- **Answer-to-contract:** q2 fields flow into entity required fields and POST contracts, uniqueness into
  409, q4 into 422/403 scenarios; completeness is content validation, not answer count.
- **SL2 pages:** profile, settings, AI settings, assistant index/task/result, help, error and empty
  states; default export setting is used by the workbench button.
- **SL3 engineering:** SQLAlchemy 2 + Alembic with a legacy 0.1.0 database migration; ports/adapters/app/
  iface separation; packaged migration resources; `docs/AI_CAPABILITIES.md`.
- JSON API for assistant preview, confirm, read, and save.
- Source tests for answer/contract sync, content completeness, BYOK encryption, no-request save, four
  capabilities, tool planning, config drift, invalid JSON, cancel, settings/export, pages, legacy
  migration, persistence, immutability, comparison, and errors.
- Real Chromium evidence against a local synthetic OpenAI-compatible HTTP server.

## Verification contract

The report outside the repository records the exact same-SHA CI run, JUnit counts, artifacts, and
screenshot checks. This file intentionally does not claim a CI result before that run exists.

## Known boundaries

- No real provider key or real model quality/latency/cost is tested. CI uses a local synthetic endpoint.
- Single-user local product: no login, tenant isolation, team roles, payment, or hosted concurrency.
- The compiler and validator are heuristic; they improve traceability, not semantic completeness proof.
- The sample is a local fixture, not real user adoption or commercial acceptance.
