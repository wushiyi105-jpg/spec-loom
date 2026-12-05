"""Assistant tasks: model judgment, explanation, draft generation and tool planning."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from typing import Any
from urllib.parse import urlparse

from spec_loom.adapters.crypto import SecretBox
from spec_loom.adapters.db import Store
from spec_loom.app.service import SpecService
from spec_loom.domain.compiler import compile_spec
from spec_loom.domain.contract import (
    apply_contract_to_entities,
    content_checks,
    parse_answer_contract,
    validate_generated_spec,
)
from spec_loom.domain.models import now_iso
from spec_loom.ports import Conflict, ModelFailure, ModelPort, ValidationError

MAX_CALLS = 3
MAX_MESSAGE_CHARS = 60_000
MAX_REPLAY_CHARS = 12_000

SYSTEM_PROMPT = """You are Spec Loom, a requirements compiler.
Work only from the supplied requirement, answers, and version history.
Return one JSON object:
{
  "judgment": {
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
                  "fields": ["id", "field"], "required": ["field"], "unique": ["field"]}],
    "interfaces": [{"method": "GET|POST|PATCH", "path": "/api/resource",
                    "resource": "resource", "purpose": "text", "contract": "text", "example": {}}],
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
- Cite requirement:N (sentence number), answer:qN, or spec:vN for every finding.
- Do not invent an answer. Mark unknown decisions needs_confirmation.
- The draft must carry answer-backed fields into entity required fields and POST contracts.
- A tool is optional; use it only to change your next decision. Never ask for shell or arbitrary URLs.
"""

TOOL_SCHEMA = {
    "read_requirement": "return raw requirement sentences; arguments: {}",
    "read_answers": "return answered and open questions; arguments: {}",
    "read_version": "return latest spec summary and diff; arguments: {version?: int}",
    "validate_contract": "validate the current draft; arguments: {}",
}


def _fingerprint(base_url: str, model: str, last4: str, version: int) -> str:
    material = f"{base_url.strip()}|{model.strip()}|{last4}|{version}".encode("utf-8")
    return "sha256:" + hashlib.sha256(material).hexdigest()


def _host(base_url: str) -> str:
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValidationError("API Base URL 必须以 http:// 或 https:// 开头并包含主机")
    return parsed.netloc


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


class AssistantService:
    def __init__(self, store: Store, service: SpecService, secrets: SecretBox, model: ModelPort):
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
        latest = self.service.latest_spec(requirement_id)
        scope = {
            "requirement_id": requirement_id,
            "title": requirement.title,
            "raw_text": requirement.raw_text,
            "audience": requirement.audience,
            "constraints": requirement.constraints,
            "requirement_updated_at": requirement.updated_at,
            "questions": [item.to_dict() for item in requirement.questions],
            "goal": _clean_text(goal, 500),
            "include_version": include_version,
            "version": latest.version if latest and include_version else 0,
            "history": (
                [{"version": item.version, "created_at": item.created_at} for item in self.service.specs(requirement_id)[:4]]
                if include_version
                else []
            ),
            "destination": {
                "host": _host(config["base_url"]),
                "model": config["model"],
                "protocol": "OpenAI-compatible chat/completions",
            },
            "sent_fields": ["原始需求", "角色/约束", "问题与回答", "所选版本摘要", "本次目标"],
            "budget_calls": MAX_CALLS,
        }
        task_id = f"ait_{uuid.uuid4().hex[:12]}"
        timestamp = now_iso()
        return self.store.create_task(
            {
                "id": task_id,
                "requirement_id": requirement_id,
                "status": "awaiting_confirmation",
                "mode": "model",
                "config_version": int(config["version"]),
                "config_fingerprint": _fingerprint(
                    config["base_url"], config["model"], config["key_last4"], int(config["version"])
                ),
                "scope_json": json.dumps(scope, ensure_ascii=False),
                "trace_json": "[]",
                "calls_used": 0,
                "budget_calls": MAX_CALLS,
                "cancel_requested": 0,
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
        fingerprint = _fingerprint(
            config["base_url"], config["model"], config["key_last4"], int(config["version"])
        )
        if int(config["version"]) != int(task["config_version"]) or fingerprint != task["config_fingerprint"]:
            raise Conflict("模型配置在预览后发生变化，请重新预览确认")
        requirement = self.service.get_requirement(task["requirement_id"])
        if requirement is None:
            raise KeyError(task["requirement_id"])
        if requirement.updated_at != task["scope"].get("requirement_updated_at"):
            raise Conflict("需求在预览后发生变化，请重新预览确认")
        self.store.update_task(task_id, status="running", updated_at=now_iso())
        return self.run(task_id)

    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        self.store.cancel_task(task_id, now_iso())
        updated = self.store.get_task(task_id) or task
        if updated["status"] == "awaiting_confirmation":
            self.store.update_task(task_id, status="cancelled", error="用户取消", updated_at=now_iso())
            updated = self.store.get_task(task_id) or updated
        return updated

    # Worker ----------------------------------------------------------------
    def run(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        requirement = self.service.get_requirement(task["requirement_id"])
        if requirement is None:
            return self._fail(task_id, "需求不存在", partial=False)
        config = self.store.get_ai_config(with_secret=True)
        if not config:
            return self._fail(task_id, "模型配置已删除", partial=False)
        messages = self._initial_messages(task, requirement)
        trace: list[dict[str, Any]] = []
        final_data: dict[str, Any] | None = None
        unread_tool = False
        state: dict[str, Any] = {"draft": None}
        try:
            for step in range(MAX_CALLS):
                current = self.store.get_task(task_id) or task
                if current.get("cancel_requested"):
                    self.store.update_task(task_id, status="cancelled", trace_json=json.dumps(trace, ensure_ascii=False), error="用户取消", updated_at=now_iso())
                    return self.store.get_task(task_id) or current
                if not self.store.reserve_call(task_id, now_iso()):
                    break
                key = self.secrets.decrypt(config["key_ciphertext"])
                raw = self.model.complete(config["base_url"], key, config["model"], messages)
                self.store.add_raw_response(task_id, step + 1, raw, now_iso())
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
                                "next_action": _clean_text(data.get("next_action"), 300),
                            }
                        )
                        final_data = data
                        unread_tool = True
                        break
                    observation = self._execute_tool(task, request, state)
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
                            "sent": True,
                            "next_action": _clean_text(data.get("next_action"), 300),
                        }
                    )
                    self.store.update_task(
                        task_id,
                        trace_json=json.dumps(trace, ensure_ascii=False),
                        updated_at=now_iso(),
                    )
                    continue
                trace.append(
                    {
                        "step": step + 1,
                        "request": None,
                        "observation": "",
                        "sent": False,
                        "next_action": _clean_text(data.get("next_action"), 300),
                    }
                )
                final_data = data
                break
            if final_data is None:
                return self._fail(task_id, "任务在没有可用响应的情况下结束", partial=True, trace=trace)
            result, status, error = self._result_from_model(task, requirement, final_data, trace, unread_tool)
            self.store.update_task(
                task_id,
                status=status,
                result_json=json.dumps(result, ensure_ascii=False),
                trace_json=json.dumps(trace, ensure_ascii=False),
                error=error,
                updated_at=now_iso(),
            )
            return self.store.get_task(task_id) or task
        except ModelFailure as exc:
            return self._fail(task_id, f"模型调用失败（{exc.category}）：{exc}", partial=False, trace=trace)
        except (ValidationError, ValueError, KeyError) as exc:
            return self._fail(task_id, f"模型响应校验失败：{exc}", partial=True, trace=trace)
        except Exception as exc:  # noqa: BLE001 - task must end with a visible error
            return self._fail(task_id, f"助手任务异常：{type(exc).__name__}: {exc}", partial=False, trace=trace)

    def _fail(self, task_id: str, error: str, *, partial: bool, trace: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        status = "partial" if partial else "failed"
        self.store.update_task(
            task_id,
            status=status,
            error=_clean_text(error, 1_000),
            trace_json=json.dumps(trace or [], ensure_ascii=False),
            updated_at=now_iso(),
        )
        return self.store.get_task(task_id) or {}

    # Save an immutable version --------------------------------------------
    def save_version(self, task_id: str, spec_json: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task["status"] not in {"succeeded", "partial"} or not task.get("result"):
            raise ValidationError("任务尚无可保存的规格")
        requirement = self.service.get_requirement(task["requirement_id"])
        if requirement is None:
            raise KeyError(task["requirement_id"])
        if requirement.updated_at != task["scope"].get("requirement_updated_at"):
            raise Conflict("需求已变化，当前草稿不能保存为版本")
        try:
            spec = json.loads(spec_json)
        except ValueError as exc:
            raise ValidationError("规格 JSON 无法解析") from exc
        if not isinstance(spec, dict):
            raise ValidationError("规格必须是 JSON 对象")
        for key in ("entities", "interfaces", "scenarios", "sources"):
            if not isinstance(spec.get(key), list):
                raise ValidationError(f"规格缺少列表字段 {key}")
        contract = task["result"].get("contract", {})
        problems = validate_generated_spec(spec, contract)
        spec["validation_problems"] = problems
        if problems:
            spec["status"] = "draft"
            spec["completeness"] = min(int(spec.get("completeness", 0)), 80)
        else:
            spec["status"] = "ready" if int(spec.get("completeness", 0)) >= 100 else "draft"
        spec["edited_by_user"] = True
        spec["generation_mode"] = spec.get("generation_mode", "model")
        saved = self.store.save_spec(requirement.id, spec)
        self.store.set_status(requirement.id, spec["status"])
        result = dict(task["result"])
        result["saved_spec"] = {"id": saved.id, "version": saved.version, "status": spec["status"]}
        self.store.update_task(
            task_id,
            status="saved",
            result_json=json.dumps(result, ensure_ascii=False),
            updated_at=now_iso(),
        )
        return self.store.get_task(task_id) or task

    # Tools -----------------------------------------------------------------
    def _execute_tool(self, task: dict[str, Any], request: Any, state: dict[str, Any]) -> str:
        if not isinstance(request, dict) or not isinstance(request.get("name"), str):
            return "TOOL_ERROR: tool_request 必须包含 name"
        name = request["name"]
        if name not in TOOL_SCHEMA:
            return f"TOOL_ERROR: 工具 {name[:80]} 未注册"
        requirement_id = task["requirement_id"]
        if name == "read_requirement":
            req = self.service.get_requirement(requirement_id)
            if req is None:
                return "TOOL_ERROR: 需求不存在"
            sentences = re.split(r"[。！？!?\n]+", req.raw_text)
            lines = [f"requirement:{index}: {text.strip()}" for index, text in enumerate(sentences, 1) if text.strip()]
            return "\n".join(lines[:12])[:4_000]
        if name == "read_answers":
            req = self.service.get_requirement(requirement_id)
            if req is None:
                return "TOOL_ERROR: 需求不存在"
            lines = []
            for question in req.questions:
                if question.status == "answered":
                    lines.append(f"answer:{question.id}: {question.answer[:500]}")
                else:
                    lines.append(f"open:{question.id}: {question.prompt}")
            return "\n".join(lines)[:6_000]
        if name == "read_version":
            versions = self.service.specs(requirement_id)
            if not versions:
                return "spec:none: 尚未生成任何版本"
            latest = versions[0]
            comparison = self.service.compare(requirement_id)
            changes = comparison["changes"][:3]
            return (
                f"spec:v{latest.version} status={latest.spec.get('status')} "
                f"completeness={latest.spec.get('completeness')}\n"
                + "\n".join(f"- {item['section']}: {item['before']} -> {item['after']}" for item in changes)
            )[:4_000]
        if name == "validate_contract":
            req = self.service.get_requirement(requirement_id)
            if req is None:
                return "TOOL_ERROR: 需求不存在"
            baseline = compile_spec(req.to_dict(), [item.to_dict() for item in req.questions])
            draft = state.get("draft") if isinstance(state.get("draft"), dict) else baseline
            contract = parse_answer_contract([item.to_dict() for item in req.questions])
            problems = validate_generated_spec(draft, contract)
            return "valid" if not problems else "\n".join(f"- {problem}" for problem in problems)
        return "TOOL_ERROR: 未实现"

    # Model output ----------------------------------------------------------
    def _initial_messages(self, task: dict[str, Any], requirement: Any) -> list[dict]:
        scope = task["scope"]
        questions = scope.get("questions", [])
        answer_lines = [
            f"answer:{item['id']}: {str(item.get('answer', ''))[:500]}"
            for item in questions
            if item.get("status") == "answered"
        ]
        open_lines = [f"open:{item['id']}: {item['prompt']}" for item in questions if item.get("status") != "answered"]
        blocks = [
            f"Title: {scope['title']}",
            f"Goal: {scope.get('goal') or '把原始需求变成可执行规格'}",
            "Raw requirement:",
            _clean_text(requirement.raw_text, 8_000),
            f"Audience: {_clean_text(requirement.audience, 300)}",
            f"Constraints: {_clean_text(requirement.constraints, 2_000)}",
            "Answers:",
            "\n".join(answer_lines) or "none",
            "Open questions:",
            "\n".join(open_lines) or "none",
        ]
        latest = self.service.latest_spec(requirement.id)
        if latest and scope.get("include_version"):
            blocks.append(
                f"Selected version spec:v{latest.version} status={latest.spec.get('status')} "
                f"completeness={latest.spec.get('completeness')}"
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
        requirement: Any,
        data: dict[str, Any],
        trace: list[dict[str, Any]],
        unread_tool: bool,
    ) -> tuple[dict[str, Any], str, str]:
        questions = [item.to_dict() for item in requirement.questions]
        baseline = compile_spec(requirement.to_dict(), questions)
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
            spec["entities"] = apply_contract_to_entities(spec["entities"], contract, requirement.raw_text)
        if not spec.get("sources"):
            spec["sources"] = baseline["sources"]
        else:
            spec["sources"] = spec["sources"][:12]
        spec["judgment"] = data.get("judgment") if isinstance(data.get("judgment"), dict) else {"findings": []}
        spec["explanation"] = data.get("explanation") if isinstance(data.get("explanation"), list) else []
        spec["generation_mode"] = "model"
        spec["model"] = {
            "host": task["scope"]["destination"]["host"],
            "model": task["scope"]["destination"]["model"],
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
        problems = validate_generated_spec(spec, contract)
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
        spec["status"] = "ready" if completeness == 100 and not unresolved and not problems else "draft"
        status = (
            "succeeded"
            if spec["status"] == "ready" and not unread_tool and not data.get("needs_review")
            else "partial"
        )
        error = ""
        if unread_tool:
            error = "第三步工具结果未再发送给模型，规格只能作为部分完成草稿"
        elif problems:
            error = "模型草稿未通过契约校验"
        elif unresolved:
            error = "仍有待确认判断"
        result = {
            "spec": spec,
            "contract": contract,
            "checks": checks,
            "problems": problems + corrections,
            "needs_review": bool(unresolved or problems or unread_tool or data.get("needs_review")),
            "next_action": _clean_text(data.get("next_action"), 300),
        }
        return result, status, error
