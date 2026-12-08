# Changelog

## 0.2.3 - 2026-12-09

- Formal spec creation is model-only: the rules compiler remains a preview/validator, while the web
  form and JSON API that used to save rule versions now return `409`.
- Markdown and JSON export require a saved `generation_mode=model` version; no rule preview or legacy
  rule version is exported as a formal result.
- The workbench labels previews as non-saveable, hides formal export until a model version exists, and
  routes the primary action to the AI assistant.
- Added a synthetic two-plan test proving distinct model drafts save distinct formal overviews and
  both export; browser evidence verifies the rule-save `409` before the model flow.

## 0.2.2 - 2026-12-05

- Tail patch for the `b69ac6e` recheck. `update_running_task` and `finish_task` now require the
  caller's lease to be strictly unexpired; the expiry boundary is `<= now` for recovery.
- Normal task reads (`get_task`, `list_tasks`, `list_recent_tasks`) recover expired running tasks to
  `partial`, so a restart followed by time passing is visible without a second restart.
- Source validation now requires interface refs and a source for every entity field; a missing map,
  missing field entry, empty ref, missing judgment, or missing explanation downgrades the result.
- Contract application no longer invents missing sources for existing model/user fields; only fields
  newly introduced by confirmed answers receive answer-backed sources.

## 0.2.1 - 2026-12-05

- Bind each model request to the same re-read configuration generation and to content/revision
  fingerprints for the requirement, answers, and selected version; deleting or replacing a key stops
  later calls and requires a new preview.
- Added atomic claim, execution token/lease, cancel-wins terminal writes, stale-run recovery, and a
  single-transaction idempotent save keyed by task.
- Kept conditional required fields and conditional unique keys distinct from global terms, and made
  save recompute completeness/checks instead of trusting browser conclusions.
- Added a confirmed source index and reference resolution, with observations marked sent only when a
  subsequent model request is actually submitted.
- Production HTTP now refuses redirects before Authorization can reach another host; browser evidence
  measures redirect-target requests and key visibility instead of writing constants.
- Added repository `AGENTS.md`, `docs/PRODUCT_STANDARD.md`, and a storage Protocol so the app layer no
  longer imports the concrete SQLite adapter.

## 0.2.0 - 2026-12-05

- Added BYOK AI assistant with encrypted local key, send-scope preview/confirm, model judgment,
  explanation, draft generation, and bounded tool planning with traces, budget, cancellation, and
  explicit failure/partial states.
- Compiled answer-backed fields, uniqueness, and error codes into entity required fields, POST
  contracts, and acceptance scenarios. Completeness is now content validation; six answers alone cannot
  reach 100%.
- Added profile, settings, AI settings, assistant index/task/result, help, error, empty and mobile pages.
  Default export format and author metadata now affect real exports.
- Replaced direct sqlite3 storage with SQLAlchemy 2 + Alembic, including an in-place migration for 0.1.0
  databases; migration resources ship in the wheel.
- Expanded tests and browser evidence, including a local synthetic OpenAI-compatible HTTP endpoint and
  no real provider key.

## 0.1.0 - 2026-12-05

- First complete vertical slice: requirement intake, questions, deterministic spec compilation, versioned specs, comparison, Markdown/JSON export, SQLite persistence, workbench UI, JSON API, CLI, tests, and CI.