# Spec Loom

Spec Loom turns a rough product requirement into a reviewable, executable specification. It keeps the
original requirement, the open questions, and the generated specification side by side so every
decision can be traced to a sentence or an answer.

Version 0.2.3 makes the BYOK model the only way to create a formal specification. The deterministic
compiler still renders an explicitly labelled `rules` preview and remains the final validator, but it
can no longer save a formal version or export. A model task must produce the draft, the user reviews
and confirms it, and only then is an immutable version written. Configuration generations, content-bound
confirmation, atomic execution/save gates, and source resolution are enforced in code; see
[the product standard](docs/PRODUCT_STANDARD.md).

## What it produces

- A requirement record with original text, actors, and constraints.
- A question list that exposes missing fields, error states, permissions, and non-functional limits.
- Answer-to-contract compilation: q2 fields become entity required fields and POST body contracts;
  q3/q4 status codes become acceptance scenarios. Answering every question alone cannot make 100%.
- A versioned specification with overview, actors, entities, request/response contracts, Given/When/Then
  scenarios, judgment, explanation, content checks, and source references. Formal versions require a
  confirmed model task; the rules compiler shows a non-saveable preview.
- A comparison between versions and Markdown/JSON exports with author metadata.
- AI assistant tasks with preview/confirm, four model capabilities, tool traces, budget, cancel, error
  and partial states. See [AI capabilities](docs/AI_CAPABILITIES.md).

## Quick start

```bash
uv sync --extra dev
uv run spec-loom init
uv run spec-loom sample
uv run spec-loom serve --port 8770
```

Open <http://127.0.0.1:8770>. The database and encrypted key file live in `~/.spec-loom` by default;
set `SPEC_LOOM_DATA_DIR` to use another directory.

## Pages

- `/app` — requirement queue
- `/app/requirements/{id}` — three-column workbench
- `/app/requirements/{id}/assistant` — preview and confirm a model task
- `/app/assistant/{task_id}` — judgment, explanation, editable draft, trace, confirm-save
- `/app/profile` — export author profile
- `/app/settings` — default export format (actually used by the workbench export button)
- `/app/settings/ai` — BYOK config, masked key, explicit connection test
- `/help` — status and workflow guide

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` | `/api/requirements` | List requirements |
| `POST` | `/api/requirements` | Create a requirement and questions |
| `GET` | `/api/requirements/{id}` | Read requirement, questions, latest spec |
| `POST` | `/api/requirements/{id}/answers` | Answer one question |
| `POST` | `/api/requirements/{id}/spec` | Rejected with `409`; rules compile is preview-only |
| `GET` | `/api/requirements/{id}/spec` | Read the latest spec |
| `POST` | `/api/requirements/{id}/assistant/preview` | Create a task awaiting confirmation |
| `POST` | `/api/assistant/{task_id}/confirm` | Confirm and run the model task |
| `GET` | `/api/assistant/{task_id}` | Read task status, result, and trace |
| `POST` | `/api/assistant/{task_id}/save` | Save an edited draft as a new version |
| `GET` | `/api/requirements/{id}/export.json` | Export requirement and spec as JSON |

## Storage

SQLAlchemy 2 + Alembic. Fresh databases create the baseline tables and the 0.2.x AI/settings/execution
tables. A legacy 0.1.0 SQLite file is stamped at the baseline revision and upgraded in place without
dropping requirements, answers, or specs.

## Development

```bash
uv run ruff check .
uv run pytest
uv run python scripts/ui_evidence.py
```

The browser evidence script runs a real Chromium session against a local synthetic OpenAI-compatible
HTTP endpoint. CI uses no real provider key and asserts the rules-save form returns `409`.

## Boundaries

Spec Loom is a local single-user specification workbench, not a code generator, hosted SaaS, or proof
that a requirement is desirable. It has no login, tenant isolation, team roles, payment, or hosted
concurrency guarantee. The compiler is heuristic and the HTTP contracts are a starting point for
implementation review. Real model quality, latency, cost, and user adoption are not verified in CI.
