# Product Brief

## Problem

A rough requirement leaves the same questions unanswered in every handoff: who can act, what fields are required, what happens on failure, where the audit trail lives, and what "done" means. Teams either write a long prose document that is hard to test or start coding and discover the gaps in review.

## Product

Spec Loom is a small workbench that keeps three things in one place:

1. the original requirement, without rewriting it;
2. a question list that exposes the missing decisions;
3. a versioned specification with actors, entities, HTTP interfaces, and Given/When/Then acceptance scenarios.

Every generated section carries trace references back to the original sentence or to an answered question.

## Primary user

A product-minded engineer, analyst, or small delivery team that needs to turn a verbal request into something a developer and a tester can both review.

## Core loop

1. Paste the requirement and optional audience/constraints.
2. Answer the six baseline questions.
3. Generate a draft specification.
4. Read the trace links and open questions.
5. Answer more, generate a new version, and compare the structure.
6. Export Markdown or JSON for the delivery ticket.

## Non-goals

- Not an LLM chat product. Generation is deterministic and offline.
- Not a full PRD editor or a replacement for product judgment.
- Not a code generator or a deployment platform.

## Acceptance boundary

The workbench is considered complete when a user can create a requirement, answer questions, generate at least two spec versions, compare them, and export both Markdown and JSON without an external key.
