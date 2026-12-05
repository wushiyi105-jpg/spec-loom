# Build Status

- Version: `0.1.0`
- Stage: first complete vertical slice
- Author: shiyi / 18384198104
- Code commit: `4a1e37994178512c0e9adaa63d6d21ab7655e728`

## Implemented

- SQLite requirement, question, and versioned spec storage.
- Deterministic compiler for actors, entities, required fields, HTTP interfaces with request/response contracts, acceptance scenarios, decisions, trace links, and completeness.
- Workbench with original requirement, question list, spec panel, comparison page, Markdown export, and JSON export.
- JSON API for create, read, answer, generate, spec read, and export.
- CLI for schema init, sample data, and server startup.
- Source tests for domain, service, HTML pages, JSON API, validation, persistence, version immutability, comparison, and export.
- GitHub Actions for Python 3.10/3.12, wheel outside source, and real Chromium screenshots.

## Verified by remote CI

- Run: `47480287615` / commit `4a1e37994178512c0e9adaa63d6d21ab7655e728`
- URL: <https://github.com/wushiyi105-jpg/spec-loom/actions/runs/47480287615>
- `source-map (3.10)`: 13 tests, 0 failures/errors, 0 skipped.
- `source-map (3.12)`: 13 tests, 0 failures/errors, 0 skipped.
- `wheel outside source`: wheel built, installed, initialized, sampled, and served from outside the checkout; `/health` returned 200.
- `ui-evidence`: 8 real Chromium screenshots at 1280, 768, and 390 widths.

## Known boundaries

- The compiler is heuristic. It produces a reviewable first contract, not a semantic proof of correctness.
- Authentication, multi-tenant storage, and concurrent version allocation are intentionally out of scope for this slice.
- The sample is a local fixture, not evidence of real user adoption.
- The JSON API is exercised through FastAPI's test client; the wheel job uses a real local HTTP health check.
