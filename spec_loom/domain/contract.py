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

OPTIONAL_MARKERS = ("可选", "非必填", "不必填")
REVIEW_FIELDS = ("审核意见", "审批意见", "驳回原因")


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


def _clauses(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[；;。\n]+", text or "") if part.strip()]


def _tokens_for(field: str) -> list[str]:
    return [token for token, mapped in FIELD_SYNONYMS if mapped == field]


def _is_optional_in(text: str, field: str) -> bool:
    for clause in _clauses(text):
        if any(token in clause for token in _tokens_for(field)) and any(
            marker in clause for marker in OPTIONAL_MARKERS
        ):
            return True
    return False


def _requires_in(text: str, field: str) -> bool:
    for clause in _clauses(text):
        if any(token in clause for token in _tokens_for(field)) and any(
            marker in clause for marker in ("必填", "必须", "不能为空", "未填", "缺失")
        ):
            return True
    return False


def parse_answer_contract(questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Turn confirmed answers into global/conditional contract terms.

    A condition is kept as a condition. "驳回时必填" must not become a global
    required field, and "未关闭申请中唯一" must not become a global unique key.
    """
    answers = _answer_map(questions)
    q1 = answers.get("q1", "")
    q2 = answers.get("q2", "")
    q3 = answers.get("q3", "")
    q4 = answers.get("q4", "")
    q5 = answers.get("q5", "")
    q6 = answers.get("q6", "")

    fields = _extract_fields(q2)
    required = [field for field in fields if field not in {"status", "title"} and not _is_optional_in(q2, field)]

    conditional_required: list[dict[str, Any]] = []
    review_text = " ".join([q2, q4])
    review_is_conditional = any(
        clause and "驳回" in clause and "意见" in clause
        and any(marker in clause for marker in ("未填", "未填写", "缺失", "不能为空"))
        for clause in _clauses(q4)
    )
    if any(token in review_text for token in REVIEW_FIELDS) or review_is_conditional:
        if "review_note" not in fields:
            fields.append("review_note")
        if "驳回" in q4 and (_requires_in(q4, "review_note") or review_is_conditional):
            conditional_required.append(
                {
                    "field": "review_note",
                    "when": "驳回",
                    "refs": ["answer:q4"],
                }
            )
        elif _requires_in(q4, "review_note") and "review_note" not in required:
            required.append("review_note")
    # Preserve the primary answer order even when a conditional field was added.
    fields = [field for field in dict.fromkeys(fields)]

    unique: list[str] = []
    conditional_unique: list[dict[str, Any]] = []
    for field in fields:
        for clause in _clauses(q2):
            if not any(token in clause for token in _tokens_for(field)) or "唯一" not in clause:
                continue
            condition = ""
            for marker in ("未关闭申请", "未关闭", "进行中", "有效申请"):
                if marker in clause:
                    condition = "未关闭申请"
                    break
            if condition:
                conditional_unique.append(
                    {"fields": [field], "when": condition, "refs": ["answer:q2"]}
                )
            elif field not in unique:
                unique.append(field)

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
        "conditional_required": conditional_required,
        "unique": unique,
        "conditional_unique": conditional_unique,
        "status_codes": status_codes,
        "error_codes": error_codes,
        "permissions": permissions,
        "audit": audit,
        "export": export,
        "notify": notify,
        "performance": performance,
        "checks": checks,
    }


def _merge_conditions(existing: Any, incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    values = [item for item in existing if isinstance(item, dict)] if isinstance(existing, list) else []
    seen = {
        (item.get("field"), item.get("when"), tuple(item.get("fields", [])))
        for item in values
    }
    for item in incoming:
        key = (item.get("field"), item.get("when"), tuple(item.get("fields", [])))
        if key not in seen:
            values.append(dict(item))
            seen.add(key)
    return values


def apply_contract_to_entities(
    entities: list[dict[str, Any]],
    contract: dict[str, Any],
    raw_text: str,
    *,
    seed_sources: bool = False,
) -> list[dict[str, Any]]:
    """Apply answer-backed fields to the primary entity, keeping conditions.

    Rule compilation seeds a complete field-to-source map. Model output and
    browser edits only gain sources for fields newly introduced by confirmed
    answers; an omitted mapping on an existing field stays missing and fails
    validation instead of being silently repaired.
    """
    if not entities:
        return entities
    if seed_sources:
        for entity in entities:
            fields = entity.get("fields") if isinstance(entity.get("fields"), list) else []
            entity["field_sources"] = {field: ["requirement:1"] for field in fields}
    primary = entities[0]
    original_fields = set(primary.get("fields", []))
    existing = list(primary.get("fields", []))
    for field in contract.get("fields", []):
        if field not in existing:
            existing.append(field)
    answer_fields = set(contract.get("fields", []))
    required = [
        field
        for field in primary.get("required", [])
        if field in existing and (field not in answer_fields or field in contract.get("required", []))
    ]
    for field in contract.get("required", []):
        if field not in required:
            required.append(field)
    primary["fields"] = existing
    primary["required"] = required
    conditional_unique_fields = {
        field for item in contract.get("conditional_unique", []) for field in item.get("fields", [])
    }
    primary["unique"] = [
        field
        for field in primary.get("unique", [])
        if field in existing and field not in conditional_unique_fields
    ]
    for field in contract.get("unique", []):
        if field not in primary["unique"]:
            primary["unique"].append(field)
    primary["conditional_required"] = _merge_conditions(
        primary.get("conditional_required"), contract.get("conditional_required", [])
    )
    primary["conditional_unique"] = _merge_conditions(
        primary.get("conditional_unique"), contract.get("conditional_unique", [])
    )
    if seed_sources:
        field_sources = {
            field: ["answer:q2"] if field in contract.get("fields", []) else ["requirement:1"]
            for field in existing
        }
        if "review_note" in existing:
            field_sources["review_note"] = ["answer:q4"]
    else:
        field_sources = (
            dict(primary.get("field_sources"))
            if isinstance(primary.get("field_sources"), dict)
            else {}
        )
        for field in existing:
            if field in original_fields or field not in answer_fields:
                continue
            field_sources[field] = ["answer:q2"]
    for item in primary["conditional_required"]:
        field = item.get("field")
        if field in existing and (seed_sources or field not in original_fields):
            field_sources.setdefault(field, item.get("refs", ["answer:q4"]))
    primary["field_sources"] = field_sources
    primary["answer_contract"] = {
        "required": list(primary["required"]),
        "conditional_required": primary["conditional_required"],
        "unique": list(primary["unique"]),
        "conditional_unique": primary["conditional_unique"],
        "raw_text_has_reason": "原因" in raw_text,
    }
    return entities


def _has_conditional_terms(value: Any) -> bool:
    if not isinstance(value, dict):
        return True
    if value.get("field") and value.get("when"):
        return True
    return bool(value.get("fields")) and bool(value.get("when"))


def _contract_has_conditions(contract_text: str, contract: dict[str, Any]) -> bool:
    for item in contract.get("conditional_required", []):
        if item.get("field") not in contract_text or item.get("when") not in contract_text:
            return False
    for item in contract.get("conditional_unique", []):
        fields = item.get("fields", [])
        if not fields or any(field not in contract_text for field in fields) or item.get("when") not in contract_text:
            return False
    return True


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
    conditional = contract.get("conditional_required", [])
    conditional_unique = contract.get("conditional_unique", [])
    contract_complete = bool(required) and all(field in contract_text for field in required)
    contract_complete = contract_complete and _contract_has_conditions(contract_text, contract)
    contract_complete = contract_complete and all(
        _has_conditional_terms(item) for item in [*conditional, *conditional_unique]
    )
    add("actors", "至少一个明确角色", bool(actors), 8)
    add("entities", "实体包含字段与必填项", bool(entities) and bool(primary.get("fields")), 10)
    add("answer_fields", "回答 q2 解析出至少两个字段", len(contract.get("fields", [])) >= 2, 18)
    add(
        "contract_fields",
        "POST 契约包含全局/条件必填与唯一约束",
        contract_complete,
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
    """Validate a model draft against global and conditional contract terms."""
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
    for item in contract.get("conditional_required", []):
        field, when = item.get("field"), item.get("when")
        if field not in fields:
            problems.append(f"模型草稿缺少条件字段: {field}")
        if field not in post_text or when not in post_text:
            problems.append(f"POST 契约缺少条件必填: {when}时{field}")
        entity_conditions = primary.get("conditional_required", []) if isinstance(primary, dict) else []
        if not any(
            condition.get("field") == field and condition.get("when") == when
            for condition in entity_conditions
            if isinstance(condition, dict)
        ):
            problems.append(f"实体未表达条件必填: {when}时{field}")
    for field in contract.get("unique", []):
        if field not in post_text:
            problems.append(f"POST 契约缺少唯一约束: {field}")
    for item in contract.get("conditional_unique", []):
        for field in item.get("fields", []):
            if field not in post_text or item.get("when") not in post_text:
                problems.append(f"POST 契约缺少条件唯一: {item.get('when')}时{field}")
        entity_conditions = primary.get("conditional_unique", []) if isinstance(primary, dict) else []
        if not any(
            condition.get("fields") == item.get("fields") and condition.get("when") == item.get("when")
            for condition in entity_conditions
            if isinstance(condition, dict)
        ):
            problems.append(f"实体未表达条件唯一: {item.get('when')}时{','.join(item.get('fields', []))}")
    scenario_text = " ".join(str(item.get("then", "")) for item in spec.get("scenarios", []) if isinstance(item, dict))
    for code in contract.get("error_codes", []):
        if str(code) not in scenario_text and str(code) not in post_text:
            problems.append(f"验收场景缺少错误码: {code}")
    if not spec.get("sources"):
        problems.append("规格缺少来源对照")
    return problems
