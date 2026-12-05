# Product Brief

Version 0.2.2 · 2026-12-05

## Problem

A rough requirement leaves the same questions unanswered at every handoff: who can act, what fields are
required, what happens on failure, where the audit trail lives, and what "done" means. A prose document
is hard to test; starting to code moves the gaps into review.

## Product

Spec Loom keeps three things in one place:

1. the original requirement, without rewriting it;
2. a question list that exposes missing decisions;
3. a versioned specification with actors, entities, HTTP contracts, Given/When/Then scenarios, judgment,
   explanation, content checks, and trace references.

The deterministic compiler is the offline mode and final validator. An optional BYOK model adds
judgment, explanation, draft generation, and bounded tool planning. A model draft is never saved
automatically; the user confirms an immutable version.

## Primary user

A product-minded engineer, analyst, or small delivery team that needs a verbal request turned into
something a developer and a tester can both review.

## Core loop

1. Paste the requirement and optional audience/constraints.
2. Answer the six baseline questions. Q2 fields and Q3/Q4 status codes must reach the contract.
3. Generate a rules draft, or preview/confirm a model assistant task.
4. Read judgment, explanation, content checks, conflicts, and source references.
5. Edit the draft and confirm-save a new version.
6. Compare versions and export Markdown or JSON with the configured author and default format.

## Non-goals

- Not a generic chat product or a code generator.
- Not a replacement for product judgment or a semantic completeness proof.
- Not a multi-tenant hosted service, payment product, or team permission system.

## Acceptance boundary

A user can create a requirement, answer questions, see answer-backed fields and error scenarios in the
contract, generate rules and optional model drafts, inspect sources/tools/status, save a new version,
compare versions, and export both formats without an external key. With BYOK, the exact send scope is
previewed before any model request, and configuration drift invalidates the confirmation.
