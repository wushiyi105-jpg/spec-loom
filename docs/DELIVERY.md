# Delivery

## Run locally

```bash
uv sync --extra dev
uv run spec-loom init
uv run spec-loom sample
uv run spec-loom serve --port 8770
```

Open <http://127.0.0.1:8770>. The sample has two rules versions so comparison has content.

## Deliverables

| Path | Purpose |
| --- | --- |
| `spec_loom/domain/compiler.py` | Requirement-to-spec compiler, contracts, scenarios, diff, export |
| `spec_loom/domain/contract.py` | Answer-to-contract extraction and content validation |
| `spec_loom/ports.py` | Model port and domain errors |
| `spec_loom/adapters/db.py` | SQLAlchemy 2 storage and Alembic upgrade |
| `spec_loom/adapters/crypto.py` | Local Fernet key storage |
| `spec_loom/adapters/model_api.py` | OpenAI-compatible BYOK adapter and scripted test double |
| `spec_loom/app/service.py` | Requirements, answers, versions, settings, profile, export |
| `spec_loom/app/assistant.py` | Preview/confirm, four capabilities, tools, budget, cancel, save |
| `spec_loom/iface/web.py` | Pages, JSON API, settings, assistant tasks |
| `spec_loom/iface/cli.py` | `init`, `sample`, `serve`, `version` |
| `spec_loom/resources/migrations/` | Alembic baseline and 0.2.0 AI/standard migration |
| `spec_loom/resources/templates/` | Landing, queue, intake, workbench, compare, assistant, settings, help, error |
| `tests/test_spec_loom.py` | Source tests for domain, service, AI, migration, pages, and API |
| `scripts/ui_evidence.py` | Real Chromium flow with a local synthetic model endpoint |
| `docs/AI_CAPABILITIES.md` | BYOK, four capabilities, lifecycle, source/completeness rules, limits |

## Evidence

The external report `reviews/spec-loom-20261205/DOUBAO_FIX_REPORT.md` records:

- exact HEAD and same-SHA CI URL;
- JUnit counts on Linux 3.10/3.12 and the wheel job;
- UI artifact, screenshot count, widths, and the model request count;
- migration, encryption, config-drift, error, partial, cancel, and save-version checks.

## Sample flow

1. `/app` shows the requirement queue.
2. Open the sample to see original text, six answered questions, two rules versions, content checks, and
   judgment/explanation when present.
3. `/app/requirements/{id}/assistant` previews the exact host/model/fields before sending.
4. Confirm runs at most three model calls; tools may read requirement, answers, version, or validate the
   current contract.
5. The task page shows the editable draft and trace. Saving creates a new immutable version.
6. `/app/requirements/{id}/export` uses the default format selected in settings.

## Boundaries

Local single-user workbench. No login, tenant isolation, team roles, payment, or hosted concurrency.
No real provider key or real model quality is verified in CI. HTTP contracts are review material, not a
generated production server.
