# Spec Loom AI capabilities

Version 0.2.3. The product remains a single-user, local requirements workbench. The deterministic
compiler is a preview and the final contract validator, not an offline way to create or export a formal
specification. A formal version is written only from a model task after an explicit user save.

## Model connection (BYOK)

- The user configures `base_url`, `model`, and API key on a dedicated AI settings page.
- The key is encrypted with Fernet and a local key file. The UI only shows a masked value.
- Saving the configuration never sends a network request. A separate, explicit "test connection"
  action is the only settings-page action that calls the model.
- Each configuration save advances a persistent generation even after a key is deleted. The task
  fingerprint includes the full ciphertext digest and generation, never a four-character key suffix.
- Every assistant task snapshots the configuration version and content-bound input fingerprint when
  the user confirms the send range. Before every model call the worker re-reads the same generation;
  a delete/replacement stops later calls and requires a new preview.
- The requirement, answers, and selected version are bound by a revision plus canonical content
  fingerprint. A same-second edit or a newly selected version cannot silently enter an old task.
- Tools and the initial message use only the confirmed scope. `read_version` refuses history when
  `include_version=false`; it does not read the live latest version.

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
- The user can cancel before or during a task. Cancel is a database state transition and wins over a
  late worker result. Budget exhaustion or lease expiry stops as `partial`; a bad response or HTTP
  failure keeps a visible error and no spec is saved.
- Confirmation claims one execution token; each call is pre-deducted only for the live unexpired
  token. A second confirmer cannot run the same task.
- Tool traces record request, observation, whether the observation was actually sent in the next
  request, and the next action.
- A generated draft is never auto-applied. Saving a version requires a second explicit confirmation,
  uses a task idempotency key, and commits the spec plus requirement/task projections in one
  transaction. A repeated save returns the existing version.
- Saving recomputes content checks from the current requirement, answers, and confirmed scope. Browser
  supplied `status`, `completeness`, and `checks` are ignored.

## Source and completeness rules

- Answers are compiled into entity fields, global required fields, conditional required fields, request
  bodies, global/conditional uniqueness constraints, and error scenarios. Answer text merely appearing
  on the page is not enough. “驳回时必填” stays conditional; “未关闭申请中唯一” is not a global unique key.
- Completeness is a content validation score: actors, entities, required fields, contracts, scenarios,
  source resolution, answer coverage, unresolved conflicts, and open questions. Answering six questions
  alone cannot make a spec 100% or `ready`.
- The rules compiler always runs as a validator. If the model draft omits an answer-backed field or
  contract, validation records the mismatch and keeps the spec `draft` or `partial`.
- Every finding, explanation, scenario, field source, and source table ref must resolve to a confirmed
  requirement sentence, answer, or selected version and must have actually been sent. Invalid,
  unauthorized, or unsent refs keep the result `draft` / `partial`.

## Rule preview

Without a model key, the workbench creates requirements and answers questions, but the compiler output
is only a labelled `rules` preview. It is not saved as a spec version, the save form returns `409`,
and Markdown/JSON export returns `409`. The user must configure a model, preview/confirm an assistant
task, review the generated draft, and explicitly save it. Every formal version carries
`generation_mode=model` plus the destination host/model and configuration generation.

## Explicit limits

- No real provider key, real model quality, latency, or cost is verified in CI. CI uses a local
  synthetic OpenAI-compatible endpoint.
- The production HTTP adapter refuses redirects. The browser evidence runs a real redirect probe and
  records the target request count and Authorization receipt; it does not hard-code zero.
- This is a local single-user product: no login, tenant isolation, team roles, payment, or hosted
  concurrency guarantee.
- The compiler and validator are heuristic. They improve traceability but do not prove a requirement is
  complete for every domain.
