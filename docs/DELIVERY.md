# Delivery

## Run locally

```bash
uv sync --extra dev
uv run spec-loom init
uv run spec-loom sample
uv run spec-loom serve --port 8770
```

Open <http://127.0.0.1:8770>. The sample creates a requirement with six answers and a labelled rules
preview; configure a BYOK model to generate and save the formal version.

## Deliverables

| Path | Purpose |
| --- | --- |
| `spec_loom/domain/compiler.py` | Requirement-to-spec compiler, contracts, scenarios, diff, export |
| `spec_loom/domain/contract.py` | Answer-to-contract extraction and content validation |
| `spec_loom/ports.py` | Model/store ports and domain errors |
| `spec_loom/adapters/db.py` | SQLAlchemy 2 storage, atomic execution gates, Alembic upgrade |
| `spec_loom/adapters/crypto.py` | Local Fernet key storage |
| `spec_loom/adapters/model_api.py` | OpenAI-compatible BYOK adapter, redirect refusal, scripted double |
| `spec_loom/app/service.py` | Requirements, answers, versions, settings, profile, export |
| `spec_loom/app/assistant.py` | Confirmed scope, generation checks, tools, budget, cancel, idempotent save |
| `spec_loom/iface/web.py` | Pages, JSON API, settings, assistant tasks |
| `spec_loom/iface/cli.py` | `init`, `sample`, `serve`, `version` |
| `spec_loom/resources/migrations/` | Alembic baseline, 0.2.x AI/standard and execution-gate migrations |
| `spec_loom/resources/templates/` | Landing, queue, intake, workbench, compare, assistant, settings, help, error |
| `tests/test_spec_loom.py` | Source tests for domain, service, AI, migration, pages, and API |
| `scripts/ui_evidence.py` | Real Chromium flow with a local synthetic model endpoint |
| `docs/AI_CAPABILITIES.md` | BYOK, four capabilities, lifecycle, source/completeness rules, limits |
| `docs/PRODUCT_STANDARD.md` | Repository product standard summary and portfolio link |

## Evidence

The external report `reviews/spec-loom-20261205/DOUBAO_FIX_REPORT.md` records:

- exact HEAD and same-SHA CI URL;
- JUnit counts on Linux 3.10/3.12 and the wheel job;
- UI artifact, screenshot count, widths, and the model request count;
- migration, encryption, config-drift, error, partial, cancel, and save-version checks.

## Sample flow

1. `/app` shows the requirement queue.
2. Open the sample to see original text, six answered questions, a rules preview, and the
   non-saveable/non-exportable boundary; configure a model to create formal versions.
3. `/app/requirements/{id}/assistant` previews the exact host/model/fields before sending.
4. Confirm runs at most three model calls; tools may read requirement, answers, version, or validate the
   current contract.
5. The task page shows the editable draft and trace. Saving creates a new immutable version.
6. `/app/requirements/{id}/export` uses the default format selected in settings.

## Boundaries

Local single-user workbench. No login, tenant isolation, team roles, payment, or hosted concurrency.
No real provider key or real model quality is verified in CI. HTTP contracts are review material, not a
generated production server.
