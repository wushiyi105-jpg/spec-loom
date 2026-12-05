# Spec Loom AI capabilities

Version 0.2.0. The product remains a single-user, local requirements workbench. The deterministic
compiler is the offline mode and the final contract validator; it is not presented as a model result.

## Model connection (BYOK)

- The user configures `base_url`, `model`, and API key on a dedicated AI settings page.
- The key is encrypted with Fernet and a local key file. The UI only shows a masked value.
- Saving the configuration never sends a network request. A separate, explicit "test connection"
  action is the only settings-page action that calls the model.
- Every assistant task snapshots the configuration version and fingerprint when the user confirms the
  send range. A later key/model change stops the next call instead of silently using a new setup.

## Four capabilities

1. **Judgment** — classifies gaps, conflicts, dependencies, and risks from the raw requirement, answers,
   and selected version. Every finding cites `requirement:N`, `answer:qN`, or `spec:vN`; unknown
   decisions are marked `needs_confirmation` instead of being invented.
2. **Explanation** — explains why an actor, field, interface, or acceptance condition exists and which
   source supports it. It separates confirmed facts from suggestions.
3. **Generation** — produces an editable draft of pages, entities/fields, request/response contracts,
   and Given/When/Then scenarios. The draft is validated, shown to the user, and saved as an immutable
   version only after explicit confirmation.
4. **Planning** — the model may request a bounded sequence of registered tools (`read_requirement`,
   `read_answers`, `read_version`, `validate_contract`), observe the result, then revise or ask a
   follow-up. The maximum is three model calls per task. There is no shell, filesystem, or arbitrary URL
   tool.

## Task lifecycle

`awaiting_confirmation` → `running` → `succeeded` / `partial` / `failed` / `cancelled`.

- Preview shows the exact source scope and destination (host/model/protocol) before sending.
- The outbound body is rebuilt from schema-validated fields with length caps; raw responses are kept
  locally for audit but never replayed verbatim.
- The user can cancel before or during a task. Budget exhaustion stops as `partial`; a bad response or
  HTTP failure keeps a visible error and no spec is saved.
- Tool traces record request, observation, whether the observation was sent, and the next action.
- A generated draft is never auto-applied. Saving a version requires a second explicit confirmation and
  the workspace/requirement revision must still match.

## Source and completeness rules

- Answers are compiled into entity fields, required fields, request bodies, uniqueness constraints, and
  error scenarios. Answer text merely appearing on the page is not enough.
- Completeness is a content validation score: actors, entities, required fields, contracts, scenarios,
  answer coverage, unresolved conflicts, and open questions. Answering six questions alone cannot make
  a spec 100% or `ready`.
- The rules compiler always runs as a validator. If the model draft omits an answer-backed field or
  contract, validation records the mismatch and keeps the spec `draft` or `partial`.

## Offline mode

Without a model key, the workbench still creates requirements, answers questions, compiles a
deterministic spec, compares versions, and exports Markdown/JSON. Every such result is labelled
`rules` / `offline`; it is never labelled as model judgment or model generation.

## Explicit limits

- No real provider key, real model quality, latency, or cost is verified in CI. CI uses a local
  synthetic OpenAI-compatible endpoint.
- This is a local single-user product: no login, tenant isolation, team roles, payment, or hosted
  concurrency guarantee.
- The compiler and validator are heuristic. They improve traceability but do not prove a requirement is
  complete for every domain.
