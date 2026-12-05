# Changelog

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