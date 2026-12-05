"""OpenAI-compatible BYOK adapter with bounded responses and explicit failures."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from spec_loom.ports import ModelFailure

MAX_RESPONSE = 2_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every 3xx before urllib can copy Authorization to a new host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class OpenAICompatibleClient:
    def __init__(self, timeout: int = 30) -> None:
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect())

    def complete(self, base_url: str, api_key: str, model: str, messages: list[dict]) -> str:
        url = base_url.rstrip("/") + "/chat/completions"
        body = json.dumps({"model": model, "messages": messages, "temperature": 0}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                category = "redirect"
            else:
                category = "auth" if exc.code in {401, 403} else "http"
            raise ModelFailure(f"模型服务返回 HTTP {exc.code}", category=category) from exc
        except TimeoutError as exc:
            raise ModelFailure("模型服务超时", category="timeout") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ModelFailure("模型服务超时", category="timeout") from exc
            raise ModelFailure(f"无法连接模型服务: {exc.reason}", category="network") from exc
        if len(raw) > MAX_RESPONSE:
            raise ModelFailure("模型响应超过 2 MB", category="too_large")
        try:
            payload = json.loads(raw.decode("utf-8"))
            content = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelFailure("模型响应不是 OpenAI-compatible chat/completions JSON", category="schema") from exc
        if not isinstance(content, str):
            raise ModelFailure("模型消息内容不是文本", category="schema")
        return content


class ScriptedModel:
    """Small test double; keeps request bodies for assertions."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    def complete(self, base_url: str, api_key: str, model: str, messages: list[dict]) -> str:
        self.calls.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        if not self.responses:
            raise ModelFailure("No scripted response left", category="script")
        return self.responses.pop(0)
