"""SQLite persistence for Spec Loom."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from spec_loom.domain.models import Question, Requirement, SpecVersion, now_iso


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def init(self) -> None:
        with self._lock, self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS requirements (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    audience TEXT NOT NULL DEFAULT '',
                    constraints TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS questions (
                    id TEXT NOT NULL,
                    requirement_id TEXT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
                    prompt TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    answer TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (requirement_id, id)
                );
                CREATE TABLE IF NOT EXISTS specs (
                    id TEXT PRIMARY KEY,
                    requirement_id TEXT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    spec_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (requirement_id, version)
                );
                CREATE INDEX IF NOT EXISTS idx_specs_requirement ON specs(requirement_id, version DESC);
                """
            )

    def create_requirement(
        self,
        title: str,
        raw_text: str,
        audience: str,
        constraints: str,
        questions: list[dict[str, Any]],
        requirement_id: str | None = None,
    ) -> Requirement:
        requirement_id = requirement_id or f"req_{uuid.uuid4().hex[:12]}"
        timestamp = now_iso()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO requirements (id, title, raw_text, audience, constraints, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)
                """,
                (requirement_id, title, raw_text, audience, constraints, timestamp, timestamp),
            )
            for item in questions:
                connection.execute(
                    """
                    INSERT INTO questions
                    (id, requirement_id, prompt, rationale, status, answer, position, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["id"],
                        requirement_id,
                        item["prompt"],
                        item["rationale"],
                        item.get("status", "open"),
                        item.get("answer", ""),
                        item["position"],
                        timestamp,
                    ),
                )
        requirement = self.get_requirement(requirement_id)
        assert requirement is not None
        return requirement

    def list_requirements(self) -> list[Requirement]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*,
                       (SELECT COUNT(*) FROM questions q WHERE q.requirement_id = r.id AND q.status = 'open') AS open_count,
                       (SELECT COUNT(*) FROM questions q WHERE q.requirement_id = r.id) AS question_count,
                       (SELECT COUNT(*) FROM specs s WHERE s.requirement_id = r.id) AS spec_count,
                       (SELECT MAX(s.version) FROM specs s WHERE s.requirement_id = r.id) AS latest_version
                FROM requirements r
                ORDER BY r.updated_at DESC
                """
            ).fetchall()
        result: list[Requirement] = []
        for row in rows:
            result.append(
                Requirement(
                    id=row["id"],
                    title=row["title"],
                    raw_text=row["raw_text"],
                    audience=row["audience"],
                    constraints=row["constraints"],
                    status=row["status"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    latest_spec={"open_count": row["open_count"], "question_count": row["question_count"], "spec_count": row["spec_count"]},
                    spec_version=row["latest_version"] or 0,
                )
            )
        return result

    def get_requirement(self, requirement_id: str) -> Requirement | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM requirements WHERE id = ?", (requirement_id,)).fetchone()
            if row is None:
                return None
            question_rows = connection.execute(
                "SELECT * FROM questions WHERE requirement_id = ? ORDER BY position, id", (requirement_id,)
            ).fetchall()
            spec_row = connection.execute(
                "SELECT * FROM specs WHERE requirement_id = ? ORDER BY version DESC LIMIT 1", (requirement_id,)
            ).fetchone()
        questions = [
            Question(
                id=item["id"],
                requirement_id=item["requirement_id"],
                prompt=item["prompt"],
                rationale=item["rationale"],
                status=item["status"],
                answer=item["answer"],
                position=item["position"],
                created_at=item["created_at"],
            )
            for item in question_rows
        ]
        latest_spec = json.loads(spec_row["spec_json"]) if spec_row else None
        return Requirement(
            id=row["id"],
            title=row["title"],
            raw_text=row["raw_text"],
            audience=row["audience"],
            constraints=row["constraints"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            questions=questions,
            latest_spec=latest_spec,
            spec_version=spec_row["version"] if spec_row else 0,
        )

    def update_requirement(
        self, requirement_id: str, title: str, raw_text: str, audience: str, constraints: str
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE requirements
                SET title = ?, raw_text = ?, audience = ?, constraints = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, raw_text, audience, constraints, now_iso(), requirement_id),
            )

    def set_status(self, requirement_id: str, status: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE requirements SET status = ?, updated_at = ? WHERE id = ?",
                (status, now_iso(), requirement_id),
            )

    def answer_question(self, requirement_id: str, question_id: str, answer: str) -> bool:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE questions
                SET answer = ?, status = 'answered'
                WHERE requirement_id = ? AND id = ?
                """,
                (answer.strip(), requirement_id, question_id),
            )
            if cursor.rowcount == 0:
                return False
            open_count = connection.execute(
                "SELECT COUNT(*) FROM questions WHERE requirement_id = ? AND status = 'open'", (requirement_id,)
            ).fetchone()[0]
            status = "ready" if open_count == 0 else "draft"
            connection.execute(
                "UPDATE requirements SET status = ?, updated_at = ? WHERE id = ?",
                (status, now_iso(), requirement_id),
            )
        return True

    def next_spec_version(self, requirement_id: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT MAX(version) AS version FROM specs WHERE requirement_id = ?", (requirement_id,)
            ).fetchone()
        return (row["version"] or 0) + 1

    def save_spec(self, requirement_id: str, spec: dict[str, Any]) -> SpecVersion:
        version = self.next_spec_version(requirement_id)
        spec_id = f"spec_{uuid.uuid4().hex[:12]}"
        timestamp = now_iso()
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO specs (id, requirement_id, version, spec_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (spec_id, requirement_id, version, json.dumps(spec, ensure_ascii=False), timestamp),
            )
        return SpecVersion(
            id=spec_id,
            requirement_id=requirement_id,
            version=version,
            spec=spec,
            created_at=timestamp,
        )

    def list_specs(self, requirement_id: str) -> list[SpecVersion]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM specs WHERE requirement_id = ? ORDER BY version DESC", (requirement_id,)
            ).fetchall()
        return [
            SpecVersion(
                id=row["id"],
                requirement_id=row["requirement_id"],
                version=row["version"],
                spec=json.loads(row["spec_json"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def get_spec(self, requirement_id: str, version: int | None = None) -> SpecVersion | None:
        with self._connect() as connection:
            if version is None:
                row = connection.execute(
                    "SELECT * FROM specs WHERE requirement_id = ? ORDER BY version DESC LIMIT 1", (requirement_id,)
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM specs WHERE requirement_id = ? AND version = ?", (requirement_id, version)
                ).fetchone()
        if row is None:
            return None
        return SpecVersion(
            id=row["id"],
            requirement_id=row["requirement_id"],
            version=row["version"],
            spec=json.loads(row["spec_json"]),
            created_at=row["created_at"],
        )
