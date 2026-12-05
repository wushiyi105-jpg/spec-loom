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
| `spec_loom/domain/compiler.py` | Deterministic requirement-to-spec compiler and diff |
| `spec_loom/adapters/db.py` | SQLite schema and persistence |
| `spec_loom/app/service.py` | Use cases: create, answer, generate, compare, export |
| `spec_loom/iface/web.py` | Workbench pages and JSON API |
| `spec_loom/iface/cli.py` | `init`, `sample`, `serve`, `version` |
| `spec_loom/resources/templates/` | Landing, queue, intake, workbench, comparison |
| `tests/` | Source tests for the domain, service, and HTTP surface |
| `scripts/ui_evidence.py` | Real Chromium screenshot evidence |

## Sample flow

1. `GET /app` shows the requirement queue.
2. Open the sample requirement to see original text, six answered questions, and two spec versions.
3. `GET /app/requirements/{id}/compare` shows what changed between v1 and v2.
4. `GET /app/requirements/{id}/export.md` returns a complete Markdown specification.

## Evidence to attach after CI

- Source test JUnit for Python 3.10 and 3.12.
- Wheel installed and started outside the checkout.
- UI screenshots at 1280, 768, and 390 widths.
- The green GitHub Actions run URL and commit SHA.
