"""Domain errors and model port for Spec Loom."""

from __future__ import annotations

from typing import Protocol


class ValidationError(ValueError):
    """Raised when a requirement, answer, configuration or spec cannot be accepted."""


class ModelFailure(RuntimeError):
    def __init__(self, message: str, *, category: str = "model") -> None:
        super().__init__(message)
        self.category = category


class Conflict(RuntimeError):
    """Raised when a confirmed scope or configuration has changed."""


class ModelPort(Protocol):
    def complete(self, base_url: str, api_key: str, model: str, messages: list[dict]) -> str:
        """Return the assistant message content from an OpenAI-compatible endpoint."""
