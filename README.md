# Spec Loom

Spec Loom turns a rough product requirement into a reviewable, executable specification. It keeps the original requirement, the open questions, and the generated specification side by side so that a team can see where every decision came from.

## What it produces

- A requirement record with the original text and constraints.
- A question list that exposes missing actors, data fields, error states, permissions, and non-functional limits.
- A versioned specification with overview, actors, entities, required fields, HTTP interfaces with request/response contracts, acceptance scenarios, and trace links.
- A comparison between two specification versions.
- Markdown and JSON exports.

The generator is deterministic. It does not call a model and does not need an API key, so the output can be tested and reviewed like ordinary code.

## Quick start

```bash
uv sync --extra dev
uv run spec-loom init
uv run spec-loom sample
uv run spec-loom serve --port 8770
```

Open <http://127.0.0.1:8770>.

The SQLite database lives in `~/.spec-loom/spec_loom.db` by default. Set `SPEC_LOOM_DATA_DIR` to use another directory.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` | `/api/requirements` | List requirements |
| `POST` | `/api/requirements` | Create a requirement and its question list |
| `GET` | `/api/requirements/{id}` | Read a requirement, questions, and latest spec |
| `POST` | `/api/requirements/{id}/answers` | Answer one question |
| `POST` | `/api/requirements/{id}/spec` | Compile and save a new specification version |
| `GET` | `/api/requirements/{id}/spec` | Read the latest specification |
| `GET` | `/api/requirements/{id}/export.json` | Export requirement and spec as JSON |

## Specification shape

```json
{
  "title": "Customer refund review",
  "status": "draft",
  "overview": "...",
  "actors": ["customer", "reviewer"],
  "entities": [{"name": "refund request", "fields": ["id", "status"]}],
  "interfaces": [{"method": "POST", "path": "/api/refunds", "purpose": "..."}],
  "scenarios": [{"name": "happy_path", "given": "...", "when": "...", "then": "..."}],
  "sources": [{"section": "actors", "refs": ["requirement:1"]}]
}
```

`status` is `draft` while any question is open and `ready` once all questions have answers.

## Development

```bash
uv run ruff check .
uv run pytest
```

The browser evidence script creates a sample workspace and writes screenshots to `artifacts/ui`:

```bash
uv run python scripts/ui_evidence.py
```

## Boundaries

Spec Loom is a specification workbench, not a code generator. It does not prove that a requirement is desirable, and it does not replace product review. The generated HTTP surface is a starting contract; teams still decide authentication, storage, and rollout details.
