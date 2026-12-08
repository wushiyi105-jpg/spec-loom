# Spec Loom agent entry

This repository is a local, single-user requirements compiler. Read this file before changing scope,
model integration, persistence, or the assistant lifecycle.

## Product boundary

- Keep the original three-column workbench: raw requirement / question list / executable spec.
- The deterministic compiler is a preview and the final contract validator. It is not a substitute
  for model judgment, explanation, generation, or planning, and it cannot save or export a formal
  specification.
- Do not turn the product back into a rules-only form. A missing model key may show a labelled
  `rules` preview, while formal save and export return `409` until a confirmed model version exists.
- Existing pages, versions, exports, SQLAlchemy 2 + Alembic, and legacy SQLite migration stay intact.

## Required reading

- [AI capabilities](docs/AI_CAPABILITIES.md)
- [Product standard](docs/PRODUCT_STANDARD.md)
- [README](README.md)
- Portfolio root standard: `D:\agent-portfolio\新项目立项与商用交付标准.md` (sections 5.3, 5.4, 7)

## Engineering rules

- Layer direction: `domain` → `ports` → `adapters` → `app` → `iface`. `app` depends on protocols in
  `ports.py`, not on the concrete SQLite adapter.
- Every model call re-reads and re-fingerprints the confirmed configuration. Configuration generations
  never move backwards; a delete/recreate cannot reuse an earlier pending confirmation.
- Confirmation, execution, cancellation, and save are atomic database operations. A worker holds an
  execution token and lease; cancel wins over a late result; one task can save at most one version.
- Save recomputes content checks from the current requirement and answers. Never trust browser-supplied
  `status`, `completeness`, or `checks`.
- Conditional requirements stay conditional: “驳回时必填” is not a global required field and
  “未关闭申请中唯一” is not a global unique key.
- Source refs must resolve inside the confirmed scope and must have actually been sent to the model.
  Tool observations are marked sent only when the next model request is submitted.
- Production HTTP refuses all redirects; `Authorization` must never reach an unconfirmed host.

## Verification

- Do not run project pytest/E2E on the local workstation for delivery. Use remote CI with synthetic
  HTTP and fixed inputs; never use a real provider key or a human-trial gate.
- Run `uv sync --locked`, `uv run ruff check .`, and `uv run pytest` in CI. Record the same-SHA run.
- A passing synthetic run proves protocol and integration only, not real-provider quality, latency,
  cost, or hosted multi-user behavior.
