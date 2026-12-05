"""Answer-to-contract extraction and content validation for Spec Loom."""

from __future__ import annotations

import re
from typing import Any


FIELD_SYNONYMS: list[tuple[str, str]] = [
    ("退款原因", "reason"),
    ("退款金额", "amount"),
    ("订单编号", "order_no"),
    ("订单号", "order_no"),
    ("客户编号", "customer_id"),
    ("客户名称", "customer_name"),
    ("审核意见", "review_note"),
    ("驳回原因", "review_note"),
    ("审批意见", "review_note"),
    ("负责人", "owner"),
    ("截止日期", "due_at"),
    ("截止时间", "due_at"),
    ("开始时间", "start_at"),
    ("结束时间", "end_at"),
    ("联系邮箱", "email"),
    ("邮箱", "email"),
    ("手机号", "phone"),
    ("附件", "attachments"),
    ("标签", "tags"),
    ("数量", "quantity"),
    ("单价", "unit_price"),
    ("金额", "amount"),
    ("原因", "reason"),
    ("状态", "status"),
    ("标题", "title"),
    ("描述", "description"),
]


def _answer_map(questions: list[dict[str, Any]]) -> dict[str, str]:
    return {
        str(item.get("id")): str(item.get("answer", "")).strip()
        for item in questions
        if item.get("status") == "answered" and str(item.get("answer", "")).strip()
    }


def _extract_fields(text: str) -> list[str]:
    fields: list[str] = []
    for token, field in FIELD_SYNONYMS:
        if token in text and field not in fields:
            fields.append(field)
    return fields


def parse_answer_contract(questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Turn confirmed answers into fields, required keys, errors and checks."""
    answers = _answer_map(questions)
    q2 = answers.get("q2", "")
    q3 = answers.get("q3", "")
    q4 = answers.get("q4", "")
    q1 = answers.get("q1", "")
    q5 = answers.get("q5", "")
    q6 = answers.get("q6", "")

    fields = _extract_fields(q2)
    optional_markers = ("可选", "非必填", "不必填")
    required = [field for field in fields if field not in {"status", "title"}]
    if any(marker in q2 for marker in optional_markers):
        # Only fields explicitly marked optional are removed; keep the default strict.
        for field in list(required):
            for token, mapped in FIELD_SYNONYMS:
                if mapped == field and re.search(rf"{re.escape(token)}[^；;。]*(可选|非必填|不必填)", q2):
                    required.remove(field)
                    break

    unique: list[str] = []
    for token, field in FIELD_SYNONYMS:
        if field in required and re.search(rf"{re.escape(token)}[^；;。]*唯一", q2):
            if field not in unique:
                unique.append(field)

    if ("驳回" in q4 or "审批" in q4) and ("意见" in q4 or "原因" in q4):
        if "review_note" not in fields:
            fields.append("review_note")
        if "review_note" not in required:
            required.append("review_note")

    status_codes = sorted({int(code) for code in re.findall(r"\b([1-5]\d\d)\b", " ".join([q3, q4]))})
    error_codes = sorted({int(code) for code in re.findall(r"\b(4\d\d|5\d\d)\b", q4)})
    permissions = {
        "create": "创建" in q1,
        "read_own": "自己" in q1,
        "read_all": "全部" in q1,
        "decide": "审批" in q1 or "批准" in q1 or "驳回" in q1,
        "deny": "无权" in q1 or "其他角色" in q1,
    }
    audit = any(word in q5 for word in ("审计", "日志", "留痕"))
    export = "导出" in q5
    notify = any(word in q5 for word in ("通知", "消息", "提醒"))
    performance = any(token in q6 for token in ("ms", "毫秒", "秒", "条", "可用性", "99."))

    checks = {
        "answer_fields": len(fields) >= 2,
        "required_fields": len(required) >= 2,
        "success_contract": 201 in status_codes or 200 in status_codes,
        "duplicate_contract": 409 in status_codes or "重复" in q3,
        "error_contract": 422 in error_codes and (403 in error_codes or "无权限" in q4),
        "permissions": permissions["create"] and (permissions["read_own"] or permissions["read_all"]),
        "audit_or_export": audit or export or notify,
        "nonfunctional": performance,
    }
    return {
        "answers": answers,
        "fields": fields,
        "required": required,
        "unique": unique,
        "status_codes": status_codes,
        "error_codes": error_codes,
        "permissions": permissions,
        "audit": audit,
        "export": export,
        "notify": notify,
        "performance": performance,
        "checks": checks,
    }


def apply_contract_to_entities(
    entities: list[dict[str, Any]], contract: dict[str, Any], raw_text: str
) -> list[dict[str, Any]]:
    """Apply answer-backed fields to the primary entity, keeping source references."""
    if not entities:
        return entities
    primary = entities[0]
    existing = list(primary.get("fields", []))
    for field in contract.get("fields", []):
        if field not in existing:
            existing.append(field)
    required = [field for field in primary.get("required", []) if field in existing]
    for field in contract.get("required", []):
        if field not in required:
            required.append(field)
    primary["fields"] = existing
    primary["required"] = required
    primary.setdefault("unique", [])
    for field in contract.get("unique", []):
        if field not in primary["unique"]:
            primary["unique"].append(field)
    primary["field_sources"] = {
        field: ["answer:q2"] if field in contract.get("fields", []) else ["requirement:1"]
        for field in existing
    }
    if "review_note" in existing:
        primary["field_sources"]["review_note"] = ["answer:q4"]
    primary["answer_contract"] = {
        "required": list(primary["required"]),
        "unique": list(primary["unique"]),
        "raw_text_has_reason": "原因" in raw_text,
    }
    return entities


def content_checks(
    *,
    actors: list[str],
    entities: list[dict[str, Any]],
    interfaces: list[dict[str, Any]],
    scenarios: list[dict[str, Any]],
    open_questions: list[str],
    contract: dict[str, Any],
    unresolved_conflicts: list[dict[str, Any]],
) -> tuple[int, list[dict[str, Any]]]:
    """Return a content score and an inspectable checklist, not answer progress."""
    checks: list[dict[str, Any]] = []

    def add(key: str, label: str, passed: bool, weight: int) -> None:
        checks.append({"key": key, "label": label, "passed": bool(passed), "weight": weight})

    primary = entities[0] if entities else {}
    post = next(
        (item for item in interfaces if item.get("method") == "POST" and item.get("resource") == primary.get("resource")),
        next((item for item in interfaces if item.get("method") == "POST"), {}),
    )
    contract_text = str(post.get("contract", ""))
    required = contract.get("required", [])
    add("actors", "至少一个明确角色", bool(actors), 8)
    add("entities", "实体包含字段与必填项", bool(entities) and bool(primary.get("fields")), 10)
    add("answer_fields", "回答 q2 解析出至少两个字段", len(contract.get("fields", [])) >= 2, 18)
    add(
        "contract_fields",
        "POST 契约包含 q2 的全部必填字段",
        bool(required) and all(field in contract_text for field in required),
        15,
    )
    add("success", "成功状态码已写入契约", bool(contract.get("checks", {}).get("success_contract")), 8)
    add("duplicate", "重复提交返回 409 或明确冲突", bool(contract.get("checks", {}).get("duplicate_contract")), 8)
    add("errors", "422 与 403 错误路径已定义", bool(contract.get("checks", {}).get("error_contract")), 8)
    add(
        "permissions",
        "角色权限包含创建与可见范围",
        bool(contract.get("checks", {}).get("permissions")),
        10,
    )
    add(
        "audit_or_export",
        "回答包含审计/通知/导出之一",
        bool(contract.get("checks", {}).get("audit_or_export")),
        5,
    )
    add(
        "scenarios",
        "四个验收场景均引用回答",
        len(scenarios) >= 4 and all(item.get("refs") for item in scenarios[:4]),
        8,
    )
    add("open", "无待回答问题", not open_questions, 1)
    add("conflicts", "无未解决冲突", not unresolved_conflicts, 1)
    score = sum(item["weight"] for item in checks if item["passed"])
    return min(100, score), checks


def validate_generated_spec(spec: dict[str, Any], contract: dict[str, Any]) -> list[str]:
    """Validate a model draft against answer-backed fields and contracts."""
    problems: list[str] = []
    entities = spec.get("entities") if isinstance(spec.get("entities"), list) else []
    primary = entities[0] if entities else {}
    fields = primary.get("fields", []) if isinstance(primary, dict) else []
    required = contract.get("required", [])
    missing_fields = [field for field in required if field not in fields]
    if missing_fields:
        problems.append("模型草稿缺少回答字段: " + ", ".join(missing_fields))
    interfaces = spec.get("interfaces") if isinstance(spec.get("interfaces"), list) else []
    post_text = " ".join(str(item.get("contract", "")) for item in interfaces if item.get("method") == "POST")
    missing_contract = [field for field in required if field not in post_text]
    if missing_contract:
        problems.append("POST 契约缺少必填字段: " + ", ".join(missing_contract))
    for field in contract.get("unique", []):
        if field not in post_text:
            problems.append(f"POST 契约缺少唯一约束: {field}")
    scenario_text = " ".join(str(item.get("then", "")) for item in spec.get("scenarios", []) if isinstance(item, dict))
    for code in contract.get("error_codes", []):
        if str(code) not in scenario_text and str(code) not in post_text:
            problems.append(f"验收场景缺少错误码: {code}")
    if not spec.get("sources"):
        problems.append("规格缺少来源对照")
    return problems
