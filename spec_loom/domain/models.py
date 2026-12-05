"""Domain records for Spec Loom."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class Requirement:
    id: str
    title: str
    raw_text: str
    audience: str
    constraints: str
    status: str
    created_at: str
    updated_at: str
    revision: int = 1
    questions: list["Question"] = field(default_factory=list)
    latest_spec: dict[str, Any] | None = None
    spec_version: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "raw_text": self.raw_text,
            "audience": self.audience,
            "constraints": self.constraints,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "revision": self.revision,
            "questions": [q.to_dict() for q in self.questions],
            "latest_spec": self.latest_spec,
            "spec_version": self.spec_version,
        }


@dataclass
class Question:
    id: str
    requirement_id: str
    prompt: str
    rationale: str
    status: str
    answer: str
    position: int
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "requirement_id": self.requirement_id,
            "prompt": self.prompt,
            "rationale": self.rationale,
            "status": self.status,
            "answer": self.answer,
            "position": self.position,
            "created_at": self.created_at,
        }


@dataclass
class SpecVersion:
    id: str
    requirement_id: str
    version: int
    spec: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "requirement_id": self.requirement_id,
            "version": self.version,
            "spec": self.spec,
            "created_at": self.created_at,
        }
