"""Assistant tasks: model judgment, explanation, draft generation and tool planning."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from spec_loom.adapters.crypto import SecretBox
from spec_loom.app.service import SpecService
from spec_loom.domain.compiler import compile_spec, split_sentences
from spec_loom.domain.contract import (
    apply_contract_to_entities,
    content_checks,
    parse_answer_contract,
    validate_generated_spec,
)
from spec_loom.domain.models import now_iso
from spec_loom.domain.sources import (
    build_source_index,
    initially_sent_refs,
    validate_source_refs,
)
from spec_loom.ports import Conflict, ModelFailure, ModelPort, StorePort, ValidationError

MAX_CALLS = 3
MAX_MESSAGE_CHARS = 60_000
MAX_REPLAY_CHARS = 12_000
LEASE_SECONDS = 120

SYSTEM_PROMPT = """You are Spec Loom, a requirements compiler.
Work only from the supplied requirement, answers, and confirmed version snapshot.
Return one JSON object:
{
  "judgment": {
    "summary": "explicit no-gap conclusion when findings is empty",
    "refs": ["requirement:1"],
    "findings": [
      {"kind": "gap|conflict|dependency|risk", "summary": "short finding",
       "refs": ["requirement:1", "answer:q2"], "needs_confirmation": true}
    ]
  },
  "explanation": [
    {"section": "actors|entities|interfaces|scenarios|constraints",
     "why": "why this decision exists", "refs": ["requirement:1"], "confirmed": false}
  ],
  "draft": {
    "actors": ["role"],
    "entities": [{"name": "name", "resource": "plural_resource",
                  "fields": ["id", "field"], "required": ["field"], "unique": ["field"],
                  "field_sources": {"id": ["requirement:1"], "field": ["answer:q2"]}}],
    "interfaces": [{"method": "GET|POST|PATCH", "path": "/api/resource",
                    "resource": "resource", "purpose": "text", "contract": "text", "example": {},
                    "refs": ["answer:q2", "answer:q3"]}],
    "scenarios": [{"name": "happy_path", "title": "text", "given": "text",
                   "when": "text", "then": "text", "refs": ["answer:q2"]}],
    "overview": "short overview"
  },
  "sources": [{"section": "entities", "label": "数据实体", "refs": ["answer:q2"]}],
  "tool_request": {"name": "read_requirement|read_answers|read_version|validate_contract",
                   "arguments": {}} or null,
  "next_action": "one sentence",
  "needs_review": false
}
Rules:
- Cite requirement:N (sentence number), answer:qN, or spec:vN for every finding, every explanation and every interface.
- Every entity field needs field_sources; every interface needs refs. Do not omit or leave them empty.
- If no gap is found, return judgment.summary plus judgment.refs and an explicit explanation; do not return an empty judgment.
- Do not invent an answer. Mark unknown decisions needs_confirmation.
- Keep global required fields and conditional requirements distinct.
- The draft must carry answer-backed fields into entity required fields and POST contracts.
- A tool is optional; use it only to change your next decision. Never ask for shell or arbitrary URLs.
"""

TOOL_SCHEMA = {
    "read_requirement": "return confirmed requirement sentences; arguments: {}",
    "read_answers": "return confirmed answered and open questions; arguments: {}",
    "read_version": "return the confirmed version summary and diff; arguments: {}",
    "validate_contract": "validate the current draft; arguments: {}",
}


def _config_fingerprint(config: dict[str, Any]) -> str:
    key_hash = hashlib.sha256(str(config.get("key_ciphertext", "")).encode("utf-8")).hexdigest()
    material = (
        f"{str(config.get('base_url', '')).strip()}|{str(config.get('model', '')).strip()}|"
        f"{key_hash}|{int(config.get('version', 0))}"
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(material).hexdigest()


def _spec_hash(spec: dict[str, Any] | None) -> str:
    if not spec:
        return ""
    payload = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _input_fingerprint(
    requirement: Any,
    include_version: bool,
    selected: Any,
) -> str:
    payload = {
        "id": requirement.id,
        "revision": int(requirement.revision),
        "title": requirement.title,
        "raw_text": requirement.raw_text,
        "audience": requirement.audience,
        "constraints": requirement.constraints,
        "questions": [
            {
                "id": item.id,
                "prompt": item.prompt,
                "status": item.status,
                "answer": item.answer,
            }
            for item in requirement.questions
        ],
        "include_version": bool(include_version),
        "selected_version": int(selected.version) if selected else 0,
        "selected_spec_hash": _spec_hash(selected.spec) if selected else "",
    }
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _host(base_url: str) -> str:
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("API Base URL 必须以 http:// 或 https:// 开头并包含主机")
    return parsed.netloc


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


class AssistantService:
    def __init__(self, store: StorePort, service: SpecService, secrets: SecretBox, model: ModelPort):
        self.store = store
        self.service = service
        self.secrets = secrets
        self.model = model

    # Preview and confirmation ---------------------------------------------
    def preview(self, requirement_id: str, goal: str = "", include_version: bool = True) -> dict[str, Any]:
        requirement = self.service.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        config = self.store.get_ai_config(with_secret=True)
        if not config:
            raise ValidationError("尚未配置模型。可继续使用规则离线模式，或先到 AI 设置填写 BYOK。")
        versions = self.service.specs(requirement_id)
        latest = versions[0] if versions else None
        selected = latest if latest and include_version else None
        comparison = self.service.compare(requirement_id) if include_version else {"changes": []}
        version_context = None
        if selected is not None:
            version_context = {
                "version": selected.version,
                "status": selected.spec.get("status"),
                "completeness": selected.spec.get("completeness"),
                "summary": (
                    f"spec:v{selected.version} status={selected.spec.get('status')} "
                    f"completeness={selected.spec.get('completeness')} "
                    f"sha256={_spec_hash(selected.spec)}"
                ),
                "changes": comparison.get("changes", [])[:3],
                "spec_hash": _spec_hash(selected.spec),
            }
        questions = [item.to_dict() for item in requirement.questions]
        scope = {
            "requirement_id": requirement_id,
            "title": requirement.title,
            "raw_text": requirement.raw_text,
            "audience": requirement.audience,
            "constraints": requirement.constraints,
            "requirement_updated_at": requirement.updated_at,
            "requirement_revision": int(requirement.revision),
            "questions": questions,
            "goal": _clean_text(goal, 500),
            "include_version": include_version,
            "version_context": version_context,
            "destination": {
                "host": _host(config["base_url"]),
                "model": config["model"],
                "protocol": "OpenAI-compatible chat/completions",
            },
            "sent_fields": ["原始需求", "角色/约束", "问题与回答", "所选版本摘要", "本次目标"],
            "budget_calls": MAX_CALLS,
        }
        fingerprint = _input_fingerprint(requirement, include_version, selected)
        scope["input_fingerprint"] = fingerprint
        task_id = f"ait_{uuid.uuid4().hex[:12]}"
        timestamp = now_iso()
        return self.store.create_task(
            {
                "id": task_id,
                "requirement_id": requirement_id,
                "status": "awaiting_confirmation",
                "mode": "model",
                "config_version": int(config["version"]),
                "config_fingerprint": _config_fingerprint(config),
                "input_fingerprint": fingerprint,
                "requirement_revision": int(requirement.revision),
                "scope_json": json.dumps(scope, ensure_ascii=False),
                "result_json": None,
                "trace_json": "[]",
                "calls_used": 0,
                "budget_calls": MAX_CALLS,
                "cancel_requested": 0,
                "execution_token": "",
                "lease_expires_at": "",
                "saved_spec_id": "",
                "saved_spec_version": 0,
                "error": "",
                "created_at": timestamp,
                "updated_at": timestamp,
            }
        )

    def confirm(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task["status"] != "awaiting_confirmation":
            raise ValidationError("任务不在待确认状态")
        config = self.store.get_ai_config(with_secret=True)
        if not config:
            raise ValidationError("模型配置已删除，请重新预览")
        if _config_fingerprint(config) != task["config_fingerprint"]:
            raise Conflict("模型配置在预览后发生变化，请重新预览确认")
        requirement = self.service.get_requirement(task["requirement_id"])
        if requirement is None:
            raise KeyError(task["requirement_id"])
        if _input_fingerprint(requirement, bool(task["scope"].get("include_version")), self._selected_version(task)) != task["input_fingerprint"]:
            raise Conflict("需求、回答或所选版本在预览后发生变化，请重新预览确认")
        token = uuid.uuid4().hex
        now = now_iso()
        if not self.store.claim_task(
            task_id,
            token,
            now,
            _future_iso(LEASE_SECONDS),
            requirement_revision=int(task["requirement_revision"]),
            input_fingerprint=task["input_fingerprint"],
        ):
            current = self.store.get_task(task_id) or task
            if current.get("status") == "running":
                raise Conflict("任务已在另一个执行者中运行")
            raise Conflict("任务状态已变化，请刷新后重新确认")
        return self._run_claimed(task_id, token)

    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        self.store.cancel_task(task_id, now_iso())
        return self.store.get_task(task_id) or task

    # Worker ----------------------------------------------------------------
    def _run_claimed(self, task_id: str, token: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        scope = task["scope"]
        source_index = build_source_index(scope)
        sent_refs: set[str] = initially_sent_refs(scope)
        messages = self._initial_messages(task)
        trace: list[dict[str, Any]] = []
        final_data: dict[str, Any] | None = None
        unread_tool = False
        pending_trace: int | None = None
        state: dict[str, Any] = {"draft": None}
        try:
            for step in range(MAX_CALLS):
                current = self.store.get_task(task_id)
                if current is None:
                    return {}
                if current["status"] != "running" or current.get("cancel_requested"):
                    return current
                config = self.store.get_ai_config(with_secret=True)
                if not config:
                    return self._finish(
                        task_id,
                        token,
                        "partial",
                        trace=trace,
                        error="模型配置已删除；已停止后续请求，请重新预览确认。",
                    )
                if _config_fingerprint(config) != task["config_fingerprint"]:
                    return self._finish(
                        task_id,
                        token,
                        "partial",
                        trace=trace,
                        error="模型配置在任务执行中发生变化；已停止后续请求，请重新预览确认。",
                    )
                current_requirement = self.service.get_requirement(task["requirement_id"])
                if current_requirement is None:
                    return self._finish(task_id, token, "failed", trace=trace, error="需求不存在")
                if _input_fingerprint(
                    current_requirement,
                    bool(scope.get("include_version")),
                    self._selected_version(task),
                ) != task["input_fingerprint"]:
                    return self._finish(
                        task_id,
                        token,
                        "partial",
                        trace=trace,
                        error="需求、回答或所选版本已变化；已停止后续请求，请重新预览确认。",
                    )
                if not self.store.reserve_call(task_id, token, now_iso(), _future_iso(LEASE_SECONDS)):
                    return self._finish(
                        task_id,
                        token,
                        "partial",
                        trace=trace,
                        error="模型调用预算或执行租约已用完；任务停在部分完成。",
                    )
                key = self.secrets.decrypt(config["key_ciphertext"])
                if pending_trace is not None:
                    trace[pending_trace]["sent"] = True
                    sent_refs.update(trace[pending_trace].get("refs", []))
                    if not self.store.update_running_task(
                        task_id,
                        token,
                        now_iso(),
                        trace_json=json.dumps(trace, ensure_ascii=False),
                    ):
                        return self.store.get_task(task_id) or current
                    pending_trace = None
                raw = self.model.complete(config["base_url"], key, config["model"], messages)
                self.store.add_raw_response(task_id, step + 1, raw, now_iso())
                current = self.store.get_task(task_id)
                if current is None or current["status"] != "running" or current.get("cancel_requested"):
                    return current or {}
                data = self._parse(raw)
                request = data.get("tool_request")
                state["draft"] = data.get("draft")
                if request:
                    if step + 1 >= MAX_CALLS:
                        trace.append(
                            {
                                "step": step + 1,
                                "request": request,
                                "observation": "",
                                "sent": False,
                                "refs": [],
                                "next_action": _clean_text(data.get("next_action"), 300),
                            }
                        )
                        final_data = data
                        unread_tool = True
                        break
                    observation = self._execute_tool(task, request, state)
                    observation_refs = sorted(ref for ref in source_index if ref in observation)
                    replay = self._bounded_replay(data)
                    messages.append({"role": "assistant", "content": replay})
                    messages.append(
                        {
                            "role": "user",
                            "content": "TOOL_OBSERVATION\n" + observation + "\nContinue with the JSON contract.",
                        }
                    )
                    trace.append(
                        {
                            "step": step + 1,
                            "request": request,
                            "observation": observation[:4_000],
                            "sent": False,
                            "refs": observation_refs,
                            "next_action": _clean_text(data.get("next_action"), 300),
                        }
                    )
                    pending_trace = len(trace) - 1
                    if not self.store.update_running_task(
                        task_id,
                        token,
                        now_iso(),
                        trace_json=json.dumps(trace, ensure_ascii=False),
                    ):
                        return self.store.get_task(task_id) or current
                    continue
                trace.append(
                    {
                        "step": step + 1,
                        "request": None,
                        "observation": "",
                        "sent": False,
                        "refs": [],
                        "next_action": _clean_text(data.get("next_action"), 300),
                    }
                )
                final_data = data
                break
            if final_data is None:
                return self._finish(
                    task_id,
                    token,
                    "partial",
                    trace=trace,
                    error="任务在没有可用响应的情况下结束",
                )
            current = self.store.get_task(task_id)
            if current is None or current["status"] != "running" or current.get("cancel_requested"):
                return current or {}
            result, status, error = self._result_from_model(task, final_data, trace, unread_tool, sent_refs)
            if not self.store.finish_task(
                task_id,
                token,
                status,
                result_json=json.dumps(result, ensure_ascii=False),
                trace_json=json.dumps(trace, ensure_ascii=False),
                error=error,
                now=now_iso(),
            ):
                return self.store.get_task(task_id) or current
            return self.store.get_task(task_id) or current
        except ModelFailure as exc:
            return self._finish(
                task_id,
                token,
                "failed",
                trace=trace,
                error=f"模型调用失败（{exc.category}）：{exc}",
            )
        except (ValidationError, ValueError, KeyError) as exc:
            return self._finish(
                task_id,
                token,
                "partial",
                trace=trace,
                error=f"模型响应校验失败：{exc}",
            )
        except Exception as exc:  # noqa: BLE001 - task must end with a visible error
            return self._finish(
                task_id,
                token,
                "failed",
                trace=trace,
                error=f"助手任务异常：{type(exc).__name__}: {exc}",
            )

    def _finish(
        self,
        task_id: str,
        token: str,
        status: str,
        *,
        trace: list[dict[str, Any]] | None = None,
        error: str,
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.store.finish_task(
            task_id,
            token,
            status,
            result_json=json.dumps(result, ensure_ascii=False) if result is not None else None,
            trace_json=json.dumps(trace or [], ensure_ascii=False),
            error=_clean_text(error, 1_000),
            now=now_iso(),
        )
        return self.store.get_task(task_id) or {}

    def _selected_version(self, task: dict[str, Any]) -> Any:
        context = task.get("scope", {}).get("version_context")
        if not isinstance(context, dict) or not context.get("version"):
            return None
        return self.service.store.get_spec(task["requirement_id"], int(context["version"]))

    # Save an immutable version --------------------------------------------
    def save_version(self, task_id: str, spec_json: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task["status"] == "saved" and (task.get("result") or {}).get("saved_spec"):
            return task
        if task["status"] not in {"succeeded", "partial"} or not task.get("result"):
            raise ValidationError("任务尚无可保存的规格")
        requirement = self.service.get_requirement(task["requirement_id"])
        if requirement is None:
            raise KeyError(task["requirement_id"])
        if _input_fingerprint(
            requirement,
            bool(task["scope"].get("include_version")),
            self._selected_version(task),
        ) != task["input_fingerprint"]:
            raise Conflict("需求、回答或所选版本已变化，当前草稿不能保存为版本")
        try:
            spec = json.loads(spec_json)
        except ValueError as exc:
            raise ValidationError("规格 JSON 无法解析") from exc
        if not isinstance(spec, dict):
            raise ValidationError("规格必须是 JSON 对象")
        for key in ("entities", "interfaces", "scenarios", "sources"):
            if not isinstance(spec.get(key), list):
                raise ValidationError(f"规格缺少列表字段 {key}")

        task_result = task["result"]
        task_spec = task_result.get("spec") or {}
        # Conclusions and model judgment cannot be supplied by the browser.
        spec["judgment"] = task_spec.get("judgment") or {"findings": []}
        spec["explanation"] = task_spec.get("explanation") or []
        spec["generation_mode"] = task_spec.get("generation_mode", "model")
        spec["model"] = task_spec.get("model", {})
        spec["decisions"] = [
            {"question_id": item["id"], "question": item["prompt"], "answer": item["answer"]}
            for item in task["scope"].get("questions", [])
            if item.get("status") == "answered" and item.get("answer")
        ]
        spec["open_questions"] = [
            item["prompt"] for item in task["scope"].get("questions", []) if item.get("status") != "answered"
        ]
        contract = parse_answer_contract(task["scope"].get("questions", []))
        if spec.get("entities"):
            spec["entities"] = apply_contract_to_entities(
                spec["entities"], contract, str(task["scope"].get("raw_text", ""))
            )
        source_index = build_source_index(task["scope"])
        sent_refs = initially_sent_refs(task["scope"])
        for item in task.get("trace", []):
            if item.get("sent"):
                sent_refs.update(item.get("refs", []))
        unresolved = [
            item
            for item in (spec["judgment"].get("findings") if isinstance(spec["judgment"], dict) else [])
            if isinstance(item, dict) and item.get("needs_confirmation")
        ]
        problems = validate_generated_spec(spec, contract)
        problems.extend(validate_source_refs(spec, source_index, sent_refs))
        problems.extend(task_result.get("corrections", []))
        completeness, checks = content_checks(
            actors=spec.get("actors", []),
            entities=spec.get("entities", []),
            interfaces=spec.get("interfaces", []),
            scenarios=spec.get("scenarios", []),
            open_questions=spec["open_questions"],
            contract=contract,
            unresolved_conflicts=unresolved,
        )
        if problems:
            completeness = min(completeness, 80)
        spec["completeness"] = completeness
        spec["checks"] = checks
        spec["validation_problems"] = problems
        spec["status"] = (
            "ready"
            if completeness == 100 and not unresolved and not problems and not spec["open_questions"]
            else "draft"
        )
        spec["edited_by_user"] = True
        saved, updated_task = self.store.save_task_spec(
            task_id,
            spec,
            requirement_status=spec["status"],
            expected_fingerprint=task["input_fingerprint"],
            now=now_iso(),
        )
        result = dict(task_result)
        result["saved_spec"] = {"id": saved.id, "version": saved.version, "status": spec["status"]}
        return updated_task if updated_task.get("result", {}).get("saved_spec") else {
            **updated_task,
            "result": result,
        }

    # Tools -----------------------------------------------------------------
    def _execute_tool(self, task: dict[str, Any], request: Any, state: dict[str, Any]) -> str:
        if not isinstance(request, dict) or not isinstance(request.get("name"), str):
            return "TOOL_ERROR: tool_request 必须包含 name"
        name = request["name"]
        if name not in TOOL_SCHEMA:
            return f"TOOL_ERROR: 工具 {name[:80]} 未注册"
        scope = task["scope"]
        questions = scope.get("questions", [])
        if name == "read_requirement":
            sentences = split_sentences(scope.get("raw_text", ""))
            lines = [f"requirement:{index}: {text}" for index, text in enumerate(sentences, 1)]
            return "\n".join(lines[:12])[:4_000]
        if name == "read_answers":
            lines = []
            for question in questions:
                if question.get("status") == "answered":
                    lines.append(f"answer:{question.get('id')}: {str(question.get('answer', ''))[:500]}")
                else:
                    lines.append(f"open:{question.get('id')}: {question.get('prompt')}")
            return "\n".join(lines)[:6_000]
        if name == "read_version":
            if not scope.get("include_version"):
                return "TOOL_ERROR: 历史版本未获准；本次确认范围只含当前需求与回答"
            context = scope.get("version_context")
            if not isinstance(context, dict) or not context.get("version"):
                return "spec:none: 尚未生成任何版本"
            changes = context.get("changes", [])
            return (
                f"spec:v{context['version']} status={context.get('status')} "
                f"completeness={context.get('completeness')} sha256={context.get('spec_hash', '')}\n"
                + "\n".join(
                    f"- {item['section']}: {item['before']} -> {item['after']}" for item in changes
                )
            )[:4_000]
        if name == "validate_contract":
            requirement = {
                "id": scope.get("requirement_id", ""),
                "title": scope.get("title", ""),
                "raw_text": scope.get("raw_text", ""),
                "audience": scope.get("audience", ""),
                "constraints": scope.get("constraints", ""),
                "updated_at": scope.get("requirement_updated_at", ""),
            }
            baseline = compile_spec(requirement, questions)
            draft = state.get("draft") if isinstance(state.get("draft"), dict) else baseline
            contract = parse_answer_contract(questions)
            problems = validate_generated_spec(draft, contract)
            source_problems = validate_source_refs(
                draft,
                build_source_index(scope),
                initially_sent_refs(scope),
            )
            problems.extend(source_problems)
            return "valid" if not problems else "\n".join(f"- {problem}" for problem in problems)
        return "TOOL_ERROR: 未实现"

    # Model output ----------------------------------------------------------
    def _initial_messages(self, task: dict[str, Any]) -> list[dict]:
        scope = task["scope"]
        questions = scope.get("questions", [])
        answer_lines = [
            f"answer:{item['id']}: {str(item.get('answer', ''))[:500]}"
            for item in questions
            if item.get("status") == "answered"
        ]
        open_lines = [
            f"open:{item['id']}: {item['prompt']}"
            for item in questions
            if item.get("status") != "answered"
        ]
        blocks = [
            f"Title: {scope['title']}",
            f"Confirmed scope fingerprint: {scope.get('input_fingerprint', '')}",
            f"Goal: {scope.get('goal') or '把原始需求变成可执行规格'}",
            "Raw requirement:",
            _clean_text(scope.get("raw_text", ""), 8_000),
            f"Audience: {_clean_text(scope.get('audience', ''), 300)}",
            f"Constraints: {_clean_text(scope.get('constraints', ''), 2_000)}",
            "Answers:",
            "\n".join(answer_lines) or "none",
            "Open questions:",
            "\n".join(open_lines) or "none",
        ]
        context = scope.get("version_context")
        if isinstance(context, dict) and context.get("version"):
            blocks.append(
                f"Selected version {context.get('summary', '')}; changes: "
                + json.dumps(context.get("changes", []), ensure_ascii=False)
            )
        content = "\n\n".join(blocks)
        return [
            {"role": "system", "content": SYSTEM_PROMPT + "\nTools: " + json.dumps(TOOL_SCHEMA, ensure_ascii=False)},
            {"role": "user", "content": content[:MAX_MESSAGE_CHARS]},
        ]

    @staticmethod
    def _parse(raw: str) -> dict[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValidationError("模型输出不是 JSON") from exc
        if not isinstance(data, dict):
            raise ValidationError("模型输出必须是 JSON 对象")
        return data

    @staticmethod
    def _bounded_replay(data: dict[str, Any]) -> str:
        safe = {
            "judgment": data.get("judgment") if isinstance(data.get("judgment"), dict) else {},
            "explanation": data.get("explanation") if isinstance(data.get("explanation"), list) else [],
            "draft": data.get("draft") if isinstance(data.get("draft"), dict) else {},
            "sources": data.get("sources") if isinstance(data.get("sources"), list) else [],
            "tool_request": data.get("tool_request") if isinstance(data.get("tool_request"), dict) else None,
            "next_action": _clean_text(data.get("next_action"), 300),
            "needs_review": bool(data.get("needs_review", False)),
        }
        text = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
        return text[:MAX_REPLAY_CHARS]

    def _result_from_model(
        self,
        task: dict[str, Any],
        data: dict[str, Any],
        trace: list[dict[str, Any]],
        unread_tool: bool,
        sent_refs: set[str],
    ) -> tuple[dict[str, Any], str, str]:
        scope = task["scope"]
        questions = scope.get("questions", [])
        requirement = {
            "id": scope.get("requirement_id", ""),
            "title": scope.get("title", ""),
            "raw_text": scope.get("raw_text", ""),
            "audience": scope.get("audience", ""),
            "constraints": scope.get("constraints", ""),
            "updated_at": scope.get("requirement_updated_at", ""),
        }
        baseline = compile_spec(requirement, questions)
        contract = parse_answer_contract(questions)
        draft = data.get("draft") if isinstance(data.get("draft"), dict) else {}
        corrections: list[str] = []
        spec = copy.deepcopy(baseline)
        for key in ("actors", "overview"):
            if draft.get(key):
                spec[key] = draft[key]
        for key in ("entities", "interfaces", "scenarios"):
            value = draft.get(key)
            if isinstance(value, list) and value:
                spec[key] = value
            else:
                corrections.append(f"draft.{key} 缺失，使用规则基线")
        if spec.get("entities") and contract.get("fields"):
            spec["entities"] = apply_contract_to_entities(
                spec["entities"], contract, scope.get("raw_text", "")
            )
        model_sources = data.get("sources") if isinstance(data.get("sources"), list) else []
        if model_sources:
            spec["sources"] = model_sources[:12]
        else:
            spec["sources"] = []
            corrections.append("draft.sources 缺失，来源对照不能成立")
        spec["judgment"] = data.get("judgment") if isinstance(data.get("judgment"), dict) else {"findings": []}
        spec["explanation"] = data.get("explanation") if isinstance(data.get("explanation"), list) else []
        spec["generation_mode"] = "model"
        spec["model"] = {
            "host": scope["destination"]["host"],
            "model": scope["destination"]["model"],
            "config_version": int(task["config_version"]),
        }
        spec["tool_trace"] = trace
        spec["corrections"] = corrections
        spec["decisions"] = [
            {"question_id": item["id"], "question": item["prompt"], "answer": item["answer"]}
            for item in questions
            if item.get("status") == "answered" and item.get("answer")
        ]
        spec["open_questions"] = [item["prompt"] for item in questions if item.get("status") != "answered"]
        findings = spec["judgment"].get("findings") if isinstance(spec["judgment"], dict) else []
        unresolved = [
            item for item in findings if isinstance(item, dict) and item.get("needs_confirmation")
        ] if isinstance(findings, list) else []
        source_index = build_source_index(scope)
        problems = validate_generated_spec(spec, contract)
        problems.extend(validate_source_refs(spec, source_index, sent_refs | initially_sent_refs(scope)))
        completeness, checks = content_checks(
            actors=spec.get("actors", []),
            entities=spec.get("entities", []),
            interfaces=spec.get("interfaces", []),
            scenarios=spec.get("scenarios", []),
            open_questions=spec["open_questions"],
            contract=contract,
            unresolved_conflicts=unresolved,
        )
        if problems or corrections:
            completeness = min(completeness, 80)
        spec["completeness"] = completeness
        spec["checks"] = checks
        spec["validation_problems"] = problems
        spec["status"] = (
            "ready"
            if completeness == 100 and not unresolved and not problems and not corrections
            else "draft"
        )
        status = (
            "succeeded"
            if spec["status"] == "ready" and not unread_tool and not data.get("needs_review")
            else "partial"
        )
        error = ""
        if unread_tool:
            error = "第三步工具结果未再发送给模型，规格只能作为部分完成草稿"
        elif problems:
            error = "模型草稿未通过契约或来源校验"
        elif corrections:
            error = "模型草稿缺少内容，已保留为部分完成草稿"
        elif unresolved:
            error = "仍有待确认判断"
        result = {
            "spec": spec,
            "contract": contract,
            "checks": checks,
            "problems": problems + corrections,
            "corrections": corrections,
            "needs_review": bool(unresolved or problems or corrections or unread_tool or data.get("needs_review")),
            "next_action": _clean_text(data.get("next_action"), 300),
        }
        return result, status, error
