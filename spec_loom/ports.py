"""Domain errors plus model and storage ports for Spec Loom."""

from __future__ import annotations

from typing import Any, Protocol

from spec_loom.domain.models import Requirement, SpecVersion


class ValidationError(ValueError):
    """Raised when a requirement, answer, configuration or spec cannot be accepted."""


class ModelFailure(RuntimeError):
    def __init__(self, message: str, *, category: str = "model") -> None:
        super().__init__(message)
        self.category = category


class Conflict(RuntimeError):
    """Raised when a confirmed scope or configuration has changed."""


class StorePort(Protocol):
    """Persistence operations used by application services.

    The app layer depends on this contract, not on SQLAlchemy or the concrete
    SQLite adapter. Implementations must provide atomic task/save gates.
    """

    def get_setting(self, key: str, default: str = "") -> str: ...
    def get_settings(self) -> dict[str, str]: ...
    def set_setting(self, key: str, value: str, now: str | None = None) -> None: ...
    def create_requirement(
        self,
        title: str,
        raw_text: str,
        audience: str,
        constraints: str,
        questions: list[dict[str, Any]],
        requirement_id: str | None = None,
    ) -> Requirement: ...
    def get_requirement(self, requirement_id: str) -> Requirement | None: ...
    def list_requirements(self) -> list[Requirement]: ...
    def answer_question(self, requirement_id: str, question_id: str, answer: str) -> bool: ...
    def save_spec(self, requirement_id: str, spec: dict[str, Any]) -> SpecVersion: ...
    def set_status(self, requirement_id: str, status: str) -> None: ...
    def get_spec(self, requirement_id: str, version: int | None = None) -> SpecVersion | None: ...
    def list_specs(self, requirement_id: str) -> list[SpecVersion]: ...
    def get_ai_config(self, *, with_secret: bool = False) -> dict[str, Any] | None: ...
    def save_ai_config(
        self,
        *,
        base_url: str,
        model: str,
        key_ciphertext: str,
        key_last4: str,
        now: str,
    ) -> dict[str, Any]: ...
    def delete_ai_config(self) -> None: ...
    def get_ai_config_generation(self) -> int: ...
    def create_task(self, fields: dict[str, Any]) -> dict[str, Any]: ...
    def get_task(self, task_id: str) -> dict[str, Any] | None: ...
    def list_tasks(self, requirement_id: str, limit: int = 8) -> list[dict[str, Any]]: ...
    def list_recent_tasks(self, limit: int = 30) -> list[dict[str, Any]]: ...
    def claim_task(
        self,
        task_id: str,
        token: str,
        now: str,
        lease_expires_at: str,
        *,
        requirement_revision: int,
        input_fingerprint: str,
    ) -> bool: ...
    def update_running_task(self, task_id: str, token: str, now: str, **values: Any) -> bool: ...
    def reserve_call(self, task_id: str, token: str, now: str, lease_expires_at: str) -> bool: ...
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
    ) -> bool: ...
    def cancel_task(self, task_id: str, now: str) -> None: ...
    def recover_stale_tasks(self, now: str) -> int: ...
    def add_raw_response(self, task_id: str, step: int, content: str, created_at: str) -> None: ...
    def list_raw_responses(self, task_id: str) -> list[dict[str, Any]]: ...
    def save_task_spec(
        self,
        task_id: str,
        spec: dict[str, Any],
        *,
        requirement_status: str,
        expected_fingerprint: str,
        now: str,
    ) -> tuple[SpecVersion, dict[str, Any]]: ...


class ModelPort(Protocol):
    def complete(self, base_url: str, api_key: str, model: str, messages: list[dict]) -> str:
        """Return the assistant message content from an OpenAI-compatible endpoint."""
