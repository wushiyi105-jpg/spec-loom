# Delivery

## Run locally

```bash
uv sync --extra dev
uv run spec-loom init
uv run spec-loom sample
uv run spec-loom serve --port 8770
```

Open <http://127.0.0.1:8770>. The sample requirement already has two spec versions, so the version comparison page has content.

## Deliverables

| Path | Purpose |
| --- | --- |
| `spec_loom/domain/compiler.py` | Deterministic requirement-to-spec compiler, contracts, and diff |
| `spec_loom/adapters/db.py` | SQLite schema and persistence |
| `spec_loom/app/service.py` | Use cases: create, answer, generate, compare, export |
| `spec_loom/iface/web.py` | Workbench pages and JSON API |
| `spec_loom/iface/cli.py` | `init`, `sample`, `serve`, `version` |
| `spec_loom/resources/templates/` | Landing, queue, intake, workbench, comparison |
| `tests/test_spec_loom.py` | 13 source tests for the domain, service, and HTTP surface |
| `scripts/ui_evidence.py` | Real Chromium screenshot evidence |

## Evidence

- CI: <https://github.com/wushiyi105-jpg/spec-loom/actions/runs/47480287615>
- Code commit: `4a1e37994178512c0e9adaa63d6d21ab7655e728`
- JUnit: Linux 3.10 and 3.12, 13 tests each, 0 failure / 0 error / 0 skipped.
- Wheel: built, installed outside the checkout, initialized, sampled, and served; `/health` returned 200.
- UI: 8 screenshots in `artifacts/ui`, covering landing, queue, workbench at 1280/768/390, and version comparison.

## Sample flow

1. `GET /app` shows the requirement queue.
2. Open the sample requirement to see original text, six answered questions, and two spec versions.
3. `GET /app/requirements/{id}/compare` shows the q4 decision change between v1 and v2.
4. `GET /app/requirements/{id}/export.md` returns a complete Markdown specification.

## Boundaries

This is a single-user workbench. It does not implement login, tenant isolation, or a production migration path. The HTTP contracts are a starting point for implementation review, not a generated server.
