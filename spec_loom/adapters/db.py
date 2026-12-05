"""SQLAlchemy 2 storage for Spec Loom, with Alembic migrations."""

from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from spec_loom.domain.models import Question, Requirement, SpecVersion, now_iso
from spec_loom.paths import MIGRATIONS_DIR
from spec_loom.ports import Conflict


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine: Engine = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            future=True,
            connect_args={"check_same_thread": False},
        )
        self._lock = threading.Lock()

    def _alembic_config(self) -> Config:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.set_main_option("sqlalchemy.url", "sqlite:///" + self.db_path.as_posix())
        config.attributes["sqlalchemy_url"] = "sqlite:///" + self.db_path.as_posix()
        return config

    @contextmanager
    def _connection(self) -> Iterator[Connection]:
        with self.engine.begin() as connection:
            yield connection

    def init(self) -> None:
        """Upgrade a fresh or legacy database without dropping existing rows."""
        with self._lock:
            with self.engine.connect() as connection:
                has_requirements = bool(
                    connection.execute(
                        text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirements'")
                    ).scalar()
                )
                has_version = bool(
                    connection.execute(
                        text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'")
                    ).scalar()
                )
            config = self._alembic_config()
            if has_requirements and not has_version:
                # 0.1.0 databases already contain the three baseline tables. Stamp the
                # baseline revision, then let 0002 add the new tables and indexes.
                command.stamp(config, "0001_initial")
            command.upgrade(config, "head")

    def migrate_down(self) -> None:
        command.downgrade(self._alembic_config(), "base")

    # Requirements -----------------------------------------------------------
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
        with self._lock, self._connection() as connection:
            connection.execute(
                text(
                    "INSERT INTO requirements(id, title, raw_text, audience, constraints, status, created_at, updated_at, revision) "
                    "VALUES(:id, :title, :raw_text, :audience, :constraints, 'draft', :created_at, :updated_at, 1)"
                ),
                {
                    "id": requirement_id,
                    "title": title,
                    "raw_text": raw_text,
                    "audience": audience,
                    "constraints": constraints,
                    "created_at": timestamp,
                    "updated_at": timestamp,
                },
            )
            for item in questions:
                connection.execute(
                    text(
                        "INSERT INTO questions(id, requirement_id, prompt, rationale, status, answer, position, created_at) "
                        "VALUES(:id, :requirement_id, :prompt, :rationale, :status, :answer, :position, :created_at)"
                    ),
                    {
                        "id": item["id"],
                        "requirement_id": requirement_id,
                        "prompt": item["prompt"],
                        "rationale": item["rationale"],
                        "status": item.get("status", "open"),
                        "answer": item.get("answer", ""),
                        "position": item["position"],
                        "created_at": timestamp,
                    },
                )
        requirement = self.get_requirement(requirement_id)
        assert requirement is not None
        return requirement

    def list_requirements(self) -> list[Requirement]:
        with self._connection() as connection:
            rows = connection.execute(
                text(
                    "SELECT r.*, "
                    "(SELECT COUNT(*) FROM questions q WHERE q.requirement_id=r.id AND q.status='open') AS open_count, "
                    "(SELECT COUNT(*) FROM questions q WHERE q.requirement_id=r.id) AS question_count, "
                    "(SELECT COUNT(*) FROM specs s WHERE s.requirement_id=r.id) AS spec_count, "
                    "(SELECT MAX(s.version) FROM specs s WHERE s.requirement_id=r.id) AS latest_version "
                    "FROM requirements r ORDER BY r.updated_at DESC"
                )
            ).fetchall()
        result: list[Requirement] = []
        for row in rows:
            data = dict(row._mapping)
            result.append(
                Requirement(
                    id=data["id"],
                    title=data["title"],
                    raw_text=data["raw_text"],
                    audience=data["audience"],
                    constraints=data["constraints"],
                    status=data["status"],
                    created_at=data["created_at"],
                    updated_at=data["updated_at"],
                    revision=data.get("revision", 1),
                    latest_spec={
                        "open_count": data["open_count"],
                        "question_count": data["question_count"],
                        "spec_count": data["spec_count"],
                    },
                    spec_version=data["latest_version"] or 0,
                )
            )
        return result

    def get_requirement(self, requirement_id: str) -> Requirement | None:
        with self._connection() as connection:
            row = connection.execute(
                text("SELECT * FROM requirements WHERE id=:id"), {"id": requirement_id}
            ).fetchone()
            if row is None:
                return None
            question_rows = connection.execute(
                text("SELECT * FROM questions WHERE requirement_id=:id ORDER BY position, id"),
                {"id": requirement_id},
            ).fetchall()
            spec_row = connection.execute(
                text("SELECT * FROM specs WHERE requirement_id=:id ORDER BY version DESC LIMIT 1"),
                {"id": requirement_id},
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
            for item in (dict(value._mapping) for value in question_rows)
        ]
        latest_spec = json.loads(spec_row._mapping["spec_json"]) if spec_row else None
        data = dict(row._mapping)
        return Requirement(
            id=data["id"],
            title=data["title"],
            raw_text=data["raw_text"],
            audience=data["audience"],
            constraints=data["constraints"],
            status=data["status"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            revision=data.get("revision", 1),
            questions=questions,
            latest_spec=latest_spec,
            spec_version=spec_row._mapping["version"] if spec_row else 0,
        )

    def update_requirement(
        self, requirement_id: str, title: str, raw_text: str, audience: str, constraints: str
    ) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                text(
                    "UPDATE requirements SET title=:title, raw_text=:raw_text, audience=:audience, "
                    "constraints=:constraints, updated_at=:updated_at, revision=revision+1 WHERE id=:id"
                ),
                {
                    "title": title,
                    "raw_text": raw_text,
                    "audience": audience,
                    "constraints": constraints,
                    "updated_at": now_iso(),
                    "id": requirement_id,
                },
            )

    def set_status(self, requirement_id: str, status: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                text("UPDATE requirements SET status=:status, updated_at=:updated_at, revision=revision+1 WHERE id=:id"),
                {"status": status, "updated_at": now_iso(), "id": requirement_id},
            )

    def answer_question(self, requirement_id: str, question_id: str, answer: str) -> bool:
        with self._lock, self._connection() as connection:
            result = connection.execute(
                text(
                    "UPDATE questions SET answer=:answer, status='answered' "
                    "WHERE requirement_id=:requirement_id AND id=:id"
                ),
                {"answer": answer.strip(), "requirement_id": requirement_id, "id": question_id},
            )
            if result.rowcount == 0:
                return False
            # Answering every question is not itself a complete spec. The next
            # generation/validation decides whether the requirement is ready.
            connection.execute(
                text("UPDATE requirements SET status='draft', updated_at=:updated_at, revision=revision+1 WHERE id=:id"),
                {"updated_at": now_iso(), "id": requirement_id},
            )
        return True

    def next_spec_version(self, requirement_id: str) -> int:
        with self._connection() as connection:
            row = connection.execute(
                text("SELECT MAX(version) AS version FROM specs WHERE requirement_id=:id"),
                {"id": requirement_id},
            ).fetchone()
        return (row._mapping["version"] or 0) + 1

    def save_spec(self, requirement_id: str, spec: dict[str, Any]) -> SpecVersion:
        with self._lock:
            version = self.next_spec_version(requirement_id)
            spec_id = f"spec_{uuid.uuid4().hex[:12]}"
            timestamp = now_iso()
            with self._connection() as connection:
                connection.execute(
                    text(
                        "INSERT INTO specs(id, requirement_id, version, spec_json, created_at) "
                        "VALUES(:id, :requirement_id, :version, :spec_json, :created_at)"
                    ),
                    {
                        "id": spec_id,
                        "requirement_id": requirement_id,
                        "version": version,
                        "spec_json": json.dumps(spec, ensure_ascii=False),
                        "created_at": timestamp,
                    },
                )
        return SpecVersion(spec_id, requirement_id, version, spec, timestamp)

    def list_specs(self, requirement_id: str) -> list[SpecVersion]:
        with self._connection() as connection:
            rows = connection.execute(
                text("SELECT * FROM specs WHERE requirement_id=:id ORDER BY version DESC"),
                {"id": requirement_id},
            ).fetchall()
        return [
            SpecVersion(
                id=row._mapping["id"],
                requirement_id=row._mapping["requirement_id"],
                version=row._mapping["version"],
                spec=json.loads(row._mapping["spec_json"]),
                created_at=row._mapping["created_at"],
            )
            for row in rows
        ]

    def get_spec(self, requirement_id: str, version: int | None = None) -> SpecVersion | None:
        with self._connection() as connection:
            if version is None:
                row = connection.execute(
                    text("SELECT * FROM specs WHERE requirement_id=:id ORDER BY version DESC LIMIT 1"),
                    {"id": requirement_id},
                ).fetchone()
            else:
                row = connection.execute(
                    text("SELECT * FROM specs WHERE requirement_id=:id AND version=:version"),
                    {"id": requirement_id, "version": version},
                ).fetchone()
        if row is None:
            return None
        return SpecVersion(
            id=row._mapping["id"],
            requirement_id=row._mapping["requirement_id"],
            version=row._mapping["version"],
            spec=json.loads(row._mapping["spec_json"]),
            created_at=row._mapping["created_at"],
        )

    # BYOK -------------------------------------------------------------------
    def get_ai_config(self, *, with_secret: bool = False) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(text("SELECT * FROM ai_config WHERE id=1")).fetchone()
        if row is None:
            return None
        data = dict(row._mapping)
        if not with_secret:
            data["key_ciphertext"] = ""
        return data

    def get_ai_config_generation(self) -> int:
        with self._connection() as connection:
            meta = connection.execute(
                text("SELECT generation FROM ai_config_meta WHERE id=1")
            ).fetchone()
            config = connection.execute(text("SELECT version FROM ai_config WHERE id=1")).fetchone()
        return max(
            int(meta._mapping["generation"]) if meta else 0,
            int(config._mapping["version"]) if config else 0,
        )

    def save_ai_config(
        self,
        *,
        base_url: str,
        model: str,
        key_ciphertext: str,
        key_last4: str,
        now: str,
    ) -> dict[str, Any]:
        """Persist a configuration and advance a non-reusable generation."""
        with self._lock, self._connection() as connection:
            meta = connection.execute(
                text("SELECT generation FROM ai_config_meta WHERE id=1")
            ).fetchone()
            config = connection.execute(text("SELECT version FROM ai_config WHERE id=1")).fetchone()
            generation = max(
                int(meta._mapping["generation"]) if meta else 0,
                int(config._mapping["version"]) if config else 0,
            ) + 1
            connection.execute(
                text(
                    "INSERT INTO ai_config(id, base_url, model, key_ciphertext, key_last4, version, updated_at) "
                    "VALUES(1, :base_url, :model, :key_ciphertext, :key_last4, :version, :now) "
                    "ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url, model=excluded.model, "
                    "key_ciphertext=excluded.key_ciphertext, key_last4=excluded.key_last4, "
                    "version=excluded.version, updated_at=excluded.updated_at"
                ),
                {
                    "base_url": base_url,
                    "model": model,
                    "key_ciphertext": key_ciphertext,
                    "key_last4": key_last4,
                    "version": generation,
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO ai_config_meta(id, generation, updated_at) VALUES(1, :generation, :now) "
                    "ON CONFLICT(id) DO UPDATE SET generation=excluded.generation, updated_at=excluded.updated_at"
                ),
                {"generation": generation, "now": now},
            )
        return self.get_ai_config() or {}

    def delete_ai_config(self) -> None:
        """Delete the secret while keeping the generation monotonic."""
        with self._lock, self._connection() as connection:
            meta = connection.execute(
                text("SELECT generation FROM ai_config_meta WHERE id=1")
            ).fetchone()
            config = connection.execute(text("SELECT version FROM ai_config WHERE id=1")).fetchone()
            generation = max(
                int(meta._mapping["generation"]) if meta else 0,
                int(config._mapping["version"]) if config else 0,
            )
            if config:
                generation += 1
            connection.execute(text("DELETE FROM ai_config WHERE id=1"))
            connection.execute(
                text(
                    "INSERT INTO ai_config_meta(id, generation, updated_at) VALUES(1, :generation, :now) "
                    "ON CONFLICT(id) DO UPDATE SET generation=excluded.generation, updated_at=excluded.updated_at"
                ),
                {"generation": generation, "now": now_iso()},
            )

    # Settings ---------------------------------------------------------------
    def get_setting(self, key: str, default: str = "") -> str:
        with self._connection() as connection:
            row = connection.execute(
                text("SELECT value FROM app_settings WHERE key=:key"), {"key": key}
            ).fetchone()
        return row._mapping["value"] if row else default

    def get_settings(self) -> dict[str, str]:
        with self._connection() as connection:
            rows = connection.execute(text("SELECT key, value FROM app_settings")).fetchall()
        return {row._mapping["key"]: row._mapping["value"] for row in rows}

    def set_setting(self, key: str, value: str, now: str | None = None) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                text(
                    "INSERT INTO app_settings(key, value, updated_at) VALUES(:key, :value, :now) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at"
                ),
                {"key": key, "value": value, "now": now or now_iso()},
            )

    # Assistant tasks --------------------------------------------------------
    @staticmethod
    def _task(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row._mapping)
        data["scope"] = json.loads(data.pop("scope_json"))
        data["result"] = json.loads(data.pop("result_json")) if data.get("result_json") else None
        data["trace"] = json.loads(data.pop("trace_json") or "[]")
        data["cancel_requested"] = bool(data.get("cancel_requested"))
        data["saved_spec_version"] = int(data.get("saved_spec_version") or 0)
        return data

    def create_task(self, fields: dict[str, Any]) -> dict[str, Any]:
        columns = [
            "id",
            "requirement_id",
            "status",
            "mode",
            "config_version",
            "config_fingerprint",
            "input_fingerprint",
            "requirement_revision",
            "scope_json",
            "result_json",
            "trace_json",
            "calls_used",
            "budget_calls",
            "cancel_requested",
            "execution_token",
            "lease_expires_at",
            "saved_spec_id",
            "saved_spec_version",
            "error",
            "created_at",
            "updated_at",
        ]
        with self._connection() as connection:
            connection.execute(
                text(
                    f"INSERT INTO assistant_tasks({','.join(columns)}) "
                    f"VALUES({','.join(':' + column for column in columns)})"
                ),
                {column: fields.get(column) for column in columns},
            )
        return self.get_task(fields["id"]) or {}

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        self.recover_stale_tasks(now_iso())
        with self._connection() as connection:
            row = connection.execute(
                text("SELECT * FROM assistant_tasks WHERE id=:id"), {"id": task_id}
            ).fetchone()
        return self._task(row)

    def list_tasks(self, requirement_id: str, limit: int = 8) -> list[dict[str, Any]]:
        self.recover_stale_tasks(now_iso())
        with self._connection() as connection:
            rows = connection.execute(
                text(
                    "SELECT * FROM assistant_tasks WHERE requirement_id=:id "
                    "ORDER BY created_at DESC LIMIT :limit"
                ),
                {"id": requirement_id, "limit": limit},
            ).fetchall()
        return [self._task(row) or {} for row in rows]

    def list_recent_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        self.recover_stale_tasks(now_iso())
        with self._connection() as connection:
            rows = connection.execute(
                text("SELECT * FROM assistant_tasks ORDER BY created_at DESC LIMIT :limit"),
                {"limit": limit},
            ).fetchall()
        return [self._task(row) or {} for row in rows]

    def claim_task(
        self,
        task_id: str,
        token: str,
        now: str,
        lease_expires_at: str,
        *,
        requirement_revision: int,
        input_fingerprint: str,
    ) -> bool:
        """Atomically move one awaiting task to running for a single executor."""
        with self._lock, self._connection() as connection:
            result = connection.execute(
                text(
                    "UPDATE assistant_tasks SET status='running', execution_token=:token, "
                    "lease_expires_at=:lease, error='', updated_at=:now "
                    "WHERE id=:id AND status='awaiting_confirmation' AND cancel_requested=0 "
                    "AND input_fingerprint=:fingerprint "
                    "AND EXISTS (SELECT 1 FROM requirements r WHERE r.id=assistant_tasks.requirement_id "
                    "AND r.revision=:revision)"
                ),
                {
                    "id": task_id,
                    "token": token,
                    "lease": lease_expires_at,
                    "now": now,
                    "fingerprint": input_fingerprint,
                    "revision": requirement_revision,
                },
            )
        return result.rowcount == 1

    def update_running_task(self, task_id: str, token: str, now: str, **values: Any) -> bool:
        """Update only the live executor and extend its lease."""
        allowed = {"trace_json", "error", "lease_expires_at"}
        fields = {key: value for key, value in values.items() if key in allowed}
        if not fields:
            return False
        assignments = ", ".join(f"{key}=:{key}" for key in fields)
        with self._connection() as connection:
            result = connection.execute(
                text(
                    f"UPDATE assistant_tasks SET {assignments}, updated_at=:now "
                    "WHERE id=:id AND status='running' AND cancel_requested=0 "
                    "AND execution_token=:token AND lease_expires_at > :now"
                ),
                {**fields, "id": task_id, "token": token, "now": now},
            )
        return result.rowcount == 1

    def reserve_call(self, task_id: str, token: str, now: str, lease_expires_at: str) -> bool:
        """Pre-deduct one call only for the current, unexpired executor."""
        with self._lock, self._connection() as connection:
            result = connection.execute(
                text(
                    "UPDATE assistant_tasks SET calls_used=calls_used+1, lease_expires_at=:lease, updated_at=:now "
                    "WHERE id=:id AND status='running' AND cancel_requested=0 "
                    "AND execution_token=:token AND lease_expires_at > :now AND calls_used < budget_calls"
                ),
                {"now": now, "lease": lease_expires_at, "id": task_id, "token": token},
            )
        return result.rowcount == 1

    def finish_task(
        self,
        task_id: str,
        token: str,
        status: str,
        *,
        result_json: str | None = None,
        trace_json: str,
        error: str,
        now: str,
    ) -> bool:
        """Write a terminal result only if this executor still owns a live task."""
        with self._lock, self._connection() as connection:
            result = connection.execute(
                text(
                    "UPDATE assistant_tasks SET status=:status, result_json=:result_json, trace_json=:trace_json, "
                    "error=:error, lease_expires_at='', updated_at=:now "
                    "WHERE id=:id AND status='running' AND cancel_requested=0 "
                    "AND execution_token=:token AND lease_expires_at > :now"
                ),
                {
                    "id": task_id,
                    "token": token,
                    "status": status,
                    "result_json": result_json,
                    "trace_json": trace_json,
                    "error": error,
                    "now": now,
                },
            )
        return result.rowcount == 1

    def cancel_task(self, task_id: str, now: str) -> None:
        """Cancel wins over any late worker write, including an in-flight call."""
        with self._lock, self._connection() as connection:
            connection.execute(
                text(
                    "UPDATE assistant_tasks SET cancel_requested=1, status='cancelled', error='用户取消', "
                    "updated_at=:now WHERE id=:id AND status IN ('awaiting_confirmation','running')"
                ),
                {"now": now, "id": task_id},
            )

    def recover_stale_tasks(self, now: str) -> int:
        """Mark interrupted executions as partial instead of pretending they resumed."""
        with self._lock, self._connection() as connection:
            result = connection.execute(
                text(
                    "UPDATE assistant_tasks SET status='partial', lease_expires_at='', "
                    "error='上次执行已中断，输入保留；请重新预览确认后运行。', updated_at=:now "
                    "WHERE status='running' AND lease_expires_at <> '' AND lease_expires_at <= :now"
                ),
                {"now": now},
            )
        return result.rowcount

    def save_task_spec(
        self,
        task_id: str,
        spec: dict[str, Any],
        *,
        requirement_status: str,
        expected_fingerprint: str,
        now: str,
    ) -> tuple[SpecVersion, dict[str, Any]]:
        """Idempotently save one spec and all projections in one transaction."""
        try:
            with self._lock, self._connection() as connection:
                task_row = connection.execute(
                    text("SELECT * FROM assistant_tasks WHERE id=:id"), {"id": task_id}
                ).fetchone()
                if task_row is None:
                    raise KeyError(task_id)
                task_data = dict(task_row._mapping)
                if task_data["status"] == "saved" and task_data.get("saved_spec_id"):
                    existing = connection.execute(
                        text("SELECT * FROM specs WHERE id=:id"), {"id": task_data["saved_spec_id"]}
                    ).fetchone()
                    if existing is not None:
                        return self._spec_version(existing), self._task(task_row) or {}
                if task_data["status"] not in {"succeeded", "partial"}:
                    raise Conflict("任务尚无可保存的规格")
                if task_data.get("input_fingerprint") != expected_fingerprint:
                    raise Conflict("任务确认范围已变化，当前草稿不能保存")
                requirement_row = connection.execute(
                    text("SELECT revision FROM requirements WHERE id=:id"),
                    {"id": task_data["requirement_id"]},
                ).fetchone()
                if requirement_row is None:
                    raise KeyError(task_data["requirement_id"])
                if int(requirement_row._mapping["revision"]) != int(task_data["requirement_revision"]):
                    raise Conflict("需求或回答已变化，当前草稿不能保存")
                spec_id = f"spec_{uuid.uuid4().hex[:12]}"
                version = int(
                    connection.execute(
                        text("SELECT MAX(version) AS version FROM specs WHERE requirement_id=:id"),
                        {"id": task_data["requirement_id"]},
                    ).scalar()
                    or 0
                ) + 1
                connection.execute(
                    text(
                        "INSERT INTO assistant_saves(task_id, spec_id, requirement_id, version, created_at) "
                        "VALUES(:task_id, :spec_id, :requirement_id, :version, :created_at)"
                    ),
                    {
                        "task_id": task_id,
                        "spec_id": spec_id,
                        "requirement_id": task_data["requirement_id"],
                        "version": version,
                        "created_at": now,
                    },
                )
                connection.execute(
                    text(
                        "INSERT INTO specs(id, requirement_id, version, spec_json, created_at) "
                        "VALUES(:id, :requirement_id, :version, :spec_json, :created_at)"
                    ),
                    {
                        "id": spec_id,
                        "requirement_id": task_data["requirement_id"],
                        "version": version,
                        "spec_json": json.dumps(spec, ensure_ascii=False),
                        "created_at": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE requirements SET status=:status, revision=revision+1, updated_at=:now "
                        "WHERE id=:id"
                    ),
                    {
                        "status": requirement_status,
                        "now": now,
                        "id": task_data["requirement_id"],
                    },
                )
                result = json.loads(task_data["result_json"]) if task_data.get("result_json") else {}
                result["saved_spec"] = {"id": spec_id, "version": version, "status": requirement_status}
                connection.execute(
                    text(
                        "UPDATE assistant_tasks SET status='saved', result_json=:result_json, "
                        "saved_spec_id=:spec_id, saved_spec_version=:version, lease_expires_at='', "
                        "updated_at=:now WHERE id=:id"
                    ),
                    {
                        "result_json": json.dumps(result, ensure_ascii=False),
                        "spec_id": spec_id,
                        "version": version,
                        "now": now,
                        "id": task_id,
                    },
                )
                saved_row = connection.execute(
                    text("SELECT * FROM specs WHERE id=:id"), {"id": spec_id}
                ).fetchone()
                task_row = connection.execute(
                    text("SELECT * FROM assistant_tasks WHERE id=:id"), {"id": task_id}
                ).fetchone()
                return self._spec_version(saved_row), self._task(task_row) or {}
        except IntegrityError:
            # Another request already inserted the idempotency key; return its version.
            task = self.get_task(task_id) or {}
            saved = (task.get("result") or {}).get("saved_spec") or {}
            if saved.get("id"):
                row = self.get_spec_by_id(saved["id"])
                if row is not None:
                    return row, task
            raise Conflict("保存请求发生并发冲突，请刷新后查看已有版本") from None

    @staticmethod
    def _spec_version(row: Any) -> SpecVersion:
        return SpecVersion(
            id=row._mapping["id"],
            requirement_id=row._mapping["requirement_id"],
            version=row._mapping["version"],
            spec=json.loads(row._mapping["spec_json"]),
            created_at=row._mapping["created_at"],
        )

    def get_spec_by_id(self, spec_id: str) -> SpecVersion | None:
        with self._connection() as connection:
            row = connection.execute(text("SELECT * FROM specs WHERE id=:id"), {"id": spec_id}).fetchone()
        return self._spec_version(row) if row is not None else None

    def add_raw_response(self, task_id: str, step: int, content: str, created_at: str) -> None:
        with self._connection() as connection:
            connection.execute(
                text(
                    "INSERT INTO raw_model_responses(task_id, step, content, created_at) "
                    "VALUES(:task_id, :step, :content, :created_at)"
                ),
                {"task_id": task_id, "step": step, "content": content, "created_at": created_at},
            )

    def list_raw_responses(self, task_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                text(
                    "SELECT id, task_id, step, content, created_at FROM raw_model_responses "
                    "WHERE task_id=:task_id ORDER BY step, id"
                ),
                {"task_id": task_id},
            ).fetchall()
        return [dict(row._mapping) for row in rows]
