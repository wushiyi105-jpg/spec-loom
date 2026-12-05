"""Deterministic requirement analysis and specification compilation."""

from __future__ import annotations

import json
import re
from typing import Any

from spec_loom.domain.contract import (
    apply_contract_to_entities,
    content_checks,
    parse_answer_contract,
    validate_generated_spec,
)

ACTOR_TERMS = [
    "财务审核员",
    "运营人员",
    "项目经理",
    "客户",
    "用户",
    "访客",
    "管理员",
    "审核员",
    "运营",
    "销售",
    "财务",
    "客服",
    "开发",
    "测试",
    "系统",
]

ENTITY_TERMS = [
    "退款申请",
    "工作台",
    "项目",
    "任务",
    "需求",
    "规格",
    "版本",
    "记录",
    "报告",
    "配置",
    "标签",
    "评论",
    "附件",
    "审批",
    "发票",
    "预算",
    "合同",
    "工单",
    "商品",
    "库存",
    "订单",
    "客户",
    "用户",
    "账号",
    "权限",
    "角色",
    "流程",
    "通知",
    "消息",
    "文档",
    "文件",
    "设备",
    "课程",
    "学生",
    "教师",
    "员工",
    "部门",
    "门店",
]

RESOURCE_MAP = {
    "用户": "users",
    "客户": "customers",
    "订单": "orders",
    "退款": "refunds",
    "申请": "applications",
    "需求": "requirements",
    "规格": "specs",
    "项目": "projects",
    "任务": "tasks",
    "报告": "reports",
    "工单": "tickets",
    "商品": "products",
    "库存": "inventory",
    "合同": "contracts",
    "发票": "invoices",
    "配置": "settings",
    "标签": "tags",
    "评论": "comments",
    "附件": "attachments",
}

BASE_FIELDS = ["id", "name", "status", "created_at"]
GENERIC_ENTITIES = {"工作台", "申请", "记录", "功能", "页面"}


def split_sentences(text: str) -> list[str]:
    """Split requirement text into stable, non-empty sentences."""
    parts = re.split(r"[。！？!?；;\n]+", text or "")
    return [part.strip(" \t\r，,") for part in parts if part.strip(" \t\r，,")]


def extract_actors(text: str, audience: str = "") -> list[str]:
    found: list[str] = []
    for value in re.split(r"[,，、/;；\s]+", audience or ""):
        value = value.strip()
        if value and value not in found:
            found.append(value)
    for term in sorted(ACTOR_TERMS, key=len, reverse=True):
        if term in (text or "") and not any(term in existing for existing in found):
            found.append(term)
    return found or ["用户"]


def extract_entities(title: str, raw_text: str) -> list[str]:
    text = f"{title or ''}\n{raw_text or ''}"
    found: list[str] = []
    for term in sorted(ENTITY_TERMS, key=len, reverse=True):
        if term in text and not any(term in existing for existing in found):
            found.append(term)
    result = [term for term in found if term not in GENERIC_ENTITIES]
    if result:
        return result[:6]
    fallback = (title or "核心对象").strip()
    return [fallback]


def resource_name(entity: str) -> str:
    for key in sorted(RESOURCE_MAP, key=len, reverse=True):
        if key in entity:
            return RESOURCE_MAP[key]
    return "objects"


FIELD_LABELS = {
    "order_no": "订单号",
    "amount": "退款金额",
    "reason": "原因",
    "review_note": "审核意见",
    "currency": "币种",
    "name": "名称",
}


def field_label(field: str) -> str:
    return FIELD_LABELS.get(field, field)


def infer_fields(entity: str, raw_text: str) -> list[str]:
    fields = list(BASE_FIELDS)
    if any(word in entity for word in ("退款", "订单", "发票", "预算")):
        fields[1:1] = ["amount", "currency"]
    if any(word in entity for word in ("客户", "用户")):
        fields.insert(1, "email")
    if "审批" in entity or "审批" in raw_text:
        fields.extend(["reviewer", "review_note"])
    if "附件" in raw_text:
        fields.append("attachments")
    if "截止" in raw_text or "日期" in raw_text:
        fields.append("due_at")
    if "状态" in raw_text and "status" not in fields:
        fields.append("status")
    return list(dict.fromkeys(fields))


def example_value(field: str) -> Any:
    if field in {"amount"}:
        return 100
    if field in {"currency"}:
        return "CNY"
    if field in {"email"}:
        return "customer@example.com"
    if field in {"status"}:
        return "pending"
    if field in {"reviewer"}:
        return "reviewer_01"
    if field in {"review_note"}:
        return "金额与订单一致"
    if field in {"attachments"}:
        return ["receipt.pdf"]
    if field in {"due_at"}:
        return "2026-12-31T18:00:00+08:00"
    return f"{field}_value"


def question_defs(raw_text: str, audience: str, constraints: str) -> list[tuple[str, str, str]]:
    text = " ".join([raw_text, audience, constraints])
    defs = [
        ("q1", "谁可以创建、查看和修改这个功能？", "权限边界决定接口鉴权和验收场景。"),
        ("q2", "核心对象需要哪些必填字段和唯一标识？", "字段清单决定实体和请求校验。"),
        ("q3", "主流程在成功、空数据和重复提交时分别返回什么？", "状态码与返回体是接口验收的可执行部分。"),
        ("q4", "哪些错误必须阻止提交，提示文案是什么？", "错误路径需要独立的验收场景。"),
        ("q5", "是否需要审计记录、导出或通知？", "审计与导出会改变实体、接口和保留策略。"),
        ("q6", "响应时间、数据量或可用性有什么限制？", "非功能约束需要写进验收门槛。"),
    ]
    if "通知" in text or "消息" in text:
        defs.append(("q7", "通知由谁触发、发给谁、失败后如何重试？", "通知链路需要明确的触发者和失败策略。"))
    if "导出" in text:
        defs.append(("q8", "导出包含哪些字段、什么格式、权限如何控制？", "导出范围和权限会影响接口设计。"))
    return defs


def build_questions(requirement_id: str, raw_text: str, audience: str, constraints: str) -> list[dict[str, Any]]:
    return [
        {
            "id": question_id,
            "requirement_id": requirement_id,
            "prompt": prompt,
            "rationale": rationale,
            "status": "open",
            "answer": "",
            "position": index,
        }
        for index, (question_id, prompt, rationale) in enumerate(question_defs(raw_text, audience, constraints), start=1)
    ]


def _answer_map(questions: list[dict[str, Any]]) -> dict[str, str]:
    return {
        item["id"]: item.get("answer", "").strip()
        for item in questions
        if item.get("status") == "answered" and item.get("answer", "").strip()
    }


def _refs(section: str, sentence_count: int, answers: dict[str, str], question_ids: list[str]) -> list[str]:
    refs = [f"requirement:{index}" for index in range(1, min(sentence_count, 3) + 1)]
    refs.extend(f"answer:{question_id}" for question_id in question_ids if question_id in answers)
    return refs


def _find_conflicts(contract: dict[str, Any], open_questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only explicit, inspectable conflicts; unknown remains an open question."""
    answers = contract.get("answers", {})
    q1 = str(answers.get("q1", ""))
    q2 = str(answers.get("q2", ""))
    q3 = str(answers.get("q3", ""))
    q4 = str(answers.get("q4", ""))
    conflicts: list[dict[str, Any]] = []
    if "所有用户" in q1 and ("无权" in q1 or "其他角色" in q1):
        conflicts.append(
            {
                "kind": "conflict",
                "summary": "q1 同时表示所有用户可访问和其他角色无权",
                "refs": ["answer:q1"],
                "needs_confirmation": True,
            }
        )
    for token, field in (("订单号", "order_no"), ("退款原因", "reason")):
        if re.search(rf"{token}[^；;。]*(非必填|可选)", q2) and re.search(rf"{token}[^；;。]*(必须|必填)", q4):
            conflicts.append(
                {
                    "kind": "conflict",
                    "summary": f"{token} 在 q2 标为可选，但在 q4 被要求必填",
                    "refs": ["answer:q2", "answer:q4"],
                    "needs_confirmation": True,
                    "field": field,
                }
            )
    if re.search(r"审核意见[^；;。]*(非必填|可选)", q2) and re.search(r"审核意见[^；;。]*(必须|必填)", q4):
        # 驳回时必填是条件约束，不等于全流程必填；只有 q4 无条件要求时才冲突。
        if "驳回" not in q4:
            conflicts.append(
                {
                    "kind": "conflict",
                    "summary": "审核意见在 q2 标为可选，但在 q4 被要求必填",
                    "refs": ["answer:q2", "answer:q4"],
                    "needs_confirmation": True,
                    "field": "review_note",
                }
            )
    q3_clauses = [item for item in re.split(r"[；;。]", q3) if item.strip()]
    if any("重复" in item and "200" in item for item in q3_clauses) and ("重复" in q4 and "409" in q4):
        conflicts.append(
            {
                "kind": "conflict",
                "summary": "重复提交在 q3 返回 200，但在 q4 返回 409",
                "refs": ["answer:q3", "answer:q4"],
                "needs_confirmation": True,
            }
        )
    if open_questions:
        conflicts.append(
            {
                "kind": "missing",
                "summary": f"仍有 {len(open_questions)} 个问题未回答，未知决策不能当成已确认",
                "refs": [f"question:{item['id']}" for item in open_questions],
                "needs_confirmation": True,
            }
        )
    return conflicts


def compile_spec(requirement: dict[str, Any], questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Compile a requirement and its answers into a versioned specification."""
    raw_text = requirement.get("raw_text", "")
    title = requirement.get("title", "未命名需求").strip()
    audience = requirement.get("audience", "").strip()
    constraints = requirement.get("constraints", "").strip()
    sentences = split_sentences(raw_text)
    answers = _answer_map(questions)
    open_questions = [item for item in questions if item.get("status") != "answered"]
    contract = parse_answer_contract(questions)

    actors = extract_actors(raw_text, audience)
    entities = extract_entities(title, raw_text)
    entity_models: list[dict[str, Any]] = []
    for name in entities:
        fields = infer_fields(name, raw_text)
        entity_models.append(
            {
                "name": name,
                "resource": resource_name(name),
                "fields": fields,
                "required": [field for field in fields if field not in {"id", "created_at", "status"}],
            }
        )
    entity_models = apply_contract_to_entities(
        entity_models, contract, raw_text, seed_sources=True
    )

    interfaces: list[dict[str, Any]] = []
    seen_resources: set[str] = set()
    for entity in entity_models:
        resource = entity["resource"]
        if resource in seen_resources:
            continue
        seen_resources.add(resource)
        fields = entity["fields"]
        required = entity["required"]
        unique = entity.get("unique", [])
        example = {field: example_value(field) for field in fields if field not in {"id", "created_at"}}
        required_text = ", ".join(required) if required else "无额外必填字段"
        entity_condition_text = "；".join(
            f"{item.get('when')}时 {item.get('field')} 必填"
            for item in entity.get("conditional_required", [])
        )
        unique_parts = []
        if unique:
            unique_parts.append(f"409 业务键重复（{', '.join(unique)}）")
        for item in entity.get("conditional_unique", []):
            labels = "/".join(field_label(field) for field in item.get("fields", []))
            ids = "/".join(item.get("fields", []))
            unique_parts.append(
                f"{labels}在{item.get('when')}中唯一，重复返回 409（{ids}）"
            )
        unique_text = "；".join(unique_parts)
        condition_suffix = f"；{entity_condition_text}" if entity_condition_text else ""
        interfaces.extend(
            [
                {
                    "method": "GET",
                    "path": f"/api/{resource}",
                    "resource": resource,
                    "purpose": f"分页列出{entity['name']}，支持状态和关键词过滤。",
                    "contract": "query: status?, q?, cursor?；200 {items, next_cursor}；403 无权限",
                    "example": {"method": "GET", "path": f"/api/{resource}?status=pending"},
                    "refs": ["requirement:1", "answer:q2", "answer:q3"],
                },
                {
                    "method": "POST",
                    "path": f"/api/{resource}",
                    "resource": resource,
                    "purpose": f"创建{entity['name']}，校验必填字段并返回唯一 id。",
                    "contract": f"body 必填: {required_text}{condition_suffix}；201 {{id, status}}；422 {{field, message}}{('；' + unique_text) if unique_text else ''}",
                    "example": {"method": "POST", "path": f"/api/{resource}", "body": example},
                    "refs": ["requirement:1", "answer:q2", "answer:q3"],
                },
                {
                    "method": "GET",
                    "path": f"/api/{resource}/{{id}}",
                    "resource": resource,
                    "purpose": f"读取单个{entity['name']}及其当前状态。",
                    "contract": "200 记录对象；404 不存在；403 无权限",
                    "example": {"method": "GET", "path": f"/api/{resource}/obj_001"},
                    "refs": ["requirement:1", "answer:q2", "answer:q3"],
                },
                {
                    "method": "PATCH",
                    "path": f"/api/{resource}/{{id}}",
                    "resource": resource,
                    "purpose": f"更新{entity['name']}的可变字段，拒绝非法状态迁移。",
                    "contract": "body: 可变字段；200 更新后对象；422 非法值；409 状态冲突",
                    "example": {
                        "method": "PATCH",
                        "path": f"/api/{resource}/obj_001",
                        "body": {"status": "approved"},
                    },
                    "refs": ["requirement:1", "answer:q2", "answer:q3"],
                },
            ]
        )

    primary_actor = actors[0] if actors else "用户"
    primary_entity = entities[0] if entities else "记录"
    required_text = ", ".join(contract.get("required", [])) or "无额外必填字段"
    conditional_required = contract.get("conditional_required", [])
    conditional_unique = contract.get("conditional_unique", [])
    condition_text = "；".join(
        f"{item.get('when')}时 {item.get('field')} 必填" for item in conditional_required
    )
    unique_parts = []
    if contract.get("unique"):
        unique_parts.append(f"409 业务键重复（{', '.join(contract['unique'])}）")
    for item in conditional_unique:
        labels = "/".join(field_label(field) for field in item.get("fields", []))
        ids = "/".join(item.get("fields", []))
        unique_parts.append(f"{labels}在{item.get('when')}中唯一，重复返回 409（{ids}）")
    unique_text = "；".join(unique_parts)
    condition_suffix = f"；{condition_text}" if condition_text else ""
    duplicate_then = (
        f"返回 409，返回已有记录的 id，{'；'.join(unique_parts)}，不产生重复数据"
        if unique_parts
        else "返回 409，返回已有记录的 id，不产生重复数据"
    )
    scenarios = [
        {
            "name": "happy_path",
            "title": f"成功创建{primary_entity}",
            "given": f"{primary_actor}已登录并打开“{title}”工作台",
            "when": f"提交包含 {required_text} 的有效{primary_entity}",
            "then": "返回 201，记录获得唯一 id，初始状态为 pending，并出现在列表中",
            "refs": ["requirement:1", "answer:q2", "answer:q3"],
        },
        {
            "name": "missing_required",
            "title": "必填字段缺失",
            "given": f"{primary_actor}已打开创建表单",
            "when": f"提交缺少 {required_text} 的请求",
            "then": "返回 422，指出具体字段，不创建记录，表单保留已填内容",
            "refs": ["answer:q2", "answer:q4"],
        },
        {
            "name": "duplicate_request",
            "title": "重复提交",
            "given": f"同一{primary_actor}已经提交过相同业务键的{primary_entity}",
            "when": "再次提交同一业务键",
            "then": duplicate_then,
            "refs": ["answer:q2", "answer:q3", "answer:q4"],
        },
        {
            "name": "forbidden",
            "title": "无权限操作",
            "given": f"{primary_actor}没有目标操作的权限",
            "when": "调用创建或修改接口",
            "then": "返回 403，不泄露记录内容，并记录一次拒绝审计",
            "refs": ["answer:q1", "answer:q4"],
        },
    ]
    conditional_review = next(
        (
            item
            for item in conditional_required
            if item.get("field") == "review_note" and item.get("when") == "驳回"
        ),
        None,
    )
    if conditional_review:
        scenarios.insert(
            2,
            {
                "name": "reject_without_note",
                "title": "驳回未填审核意见",
                "given": "财务审核员打开待审核记录并选择驳回",
                "when": "提交空的审核意见",
                "then": "返回 422，指出 review_note 必填，记录状态保持待审核",
                "refs": ["answer:q4"],
            },
        )

    unresolved_conflicts = _find_conflicts(contract, open_questions)
    content_score, checks = content_checks(
        actors=actors,
        entities=entity_models,
        interfaces=interfaces,
        scenarios=scenarios,
        open_questions=[item["prompt"] for item in open_questions],
        contract=contract,
        unresolved_conflicts=unresolved_conflicts,
    )
    validation = validate_generated_spec(
        {"entities": entity_models, "interfaces": interfaces, "scenarios": scenarios, "sources": [1]},
        contract,
    )
    if validation:
        content_score = min(content_score, 80)
    ready = content_score == 100 and not open_questions and not unresolved_conflicts

    overview_parts = sentences[:2] or [title]
    overview = " ".join(overview_parts)
    if audience and audience not in overview:
        overview = f"面向{audience}。{overview}"
    overview = overview[:260]

    ready = content_score == 100 and not open_questions and not unresolved_conflicts
    completeness = content_score

    decisions = [
        {
            "question_id": item["id"],
            "question": item["prompt"],
            "answer": item["answer"].strip(),
        }
        for item in questions
        if item.get("status") == "answered" and item.get("answer", "").strip()
    ]
    open_prompts = [item["prompt"] for item in open_questions]

    qids = [item["id"] for item in questions]
    sources = [
        {
            "section": "overview",
            "label": "原需求",
            "refs": _refs("overview", len(sentences), answers, ["q1"]),
        },
        {
            "section": "actors",
            "label": "角色与权限",
            "refs": _refs("actors", len(sentences), answers, ["q1"]),
        },
        {
            "section": "entities",
            "label": "数据实体",
            "refs": _refs("entities", len(sentences), answers, ["q2"]),
        },
        {
            "section": "interfaces",
            "label": "接口契约",
            "refs": _refs("interfaces", len(sentences), answers, ["q2", "q3"]),
        },
        {
            "section": "scenarios",
            "label": "验收场景",
            "refs": _refs("scenarios", len(sentences), answers, ["q3", "q4"]),
        },
        {
            "section": "constraints",
            "label": "非功能约束",
            "refs": _refs("constraints", len(sentences), answers, ["q6"]),
        },
    ]

    return {
        "title": title,
        "status": "ready" if ready else "draft",
        "overview": overview,
        "actors": actors,
        "entities": entity_models,
        "interfaces": interfaces,
        "scenarios": scenarios,
        "constraints": [part.strip() for part in re.split(r"[；;\n]", constraints) if part.strip()]
        or ["未指定额外约束；默认按 95% 请求在 500ms 内返回设计。"],
        "decisions": decisions,
        "open_questions": open_prompts,
        "conflicts": unresolved_conflicts,
        "checks": checks,
        "validation_problems": validation,
        "contract": {
            "fields": contract.get("fields", []),
            "required": contract.get("required", []),
            "conditional_required": contract.get("conditional_required", []),
            "unique": contract.get("unique", []),
            "conditional_unique": contract.get("conditional_unique", []),
            "status_codes": contract.get("status_codes", []),
            "error_codes": contract.get("error_codes", []),
        },
        "generation_mode": "rules",
        "sources": sources,
        "completeness": completeness,
        "question_count": len(qids),
        "answered_count": len(answers),
        "generated_from": {
            "requirement_id": requirement.get("id", ""),
            "requirement_updated_at": requirement.get("updated_at", ""),
            "answer_ids": sorted(answers),
        },
    }


def diff_specs(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a readable structural diff between two specification versions."""
    if not previous:
        return [{"section": "spec", "change": "created", "before": None, "after": "首版规格"}]
    labels = [
        ("overview", "概述"),
        ("actors", "角色"),
        ("entities", "实体"),
        ("interfaces", "接口"),
        ("scenarios", "验收场景"),
        ("constraints", "约束"),
        ("decisions", "问题决策"),
        ("status", "状态"),
    ]
    changes: list[dict[str, Any]] = []
    for key, label in labels:
        before = previous.get(key)
        after = current.get(key)
        if json.dumps(before, ensure_ascii=False, sort_keys=True) != json.dumps(after, ensure_ascii=False, sort_keys=True):
            if key == "decisions":
                before_text, after_text = _decision_summary(before, after)
            else:
                before_text, after_text = _summarize(before), _summarize(after)
            changes.append(
                {
                    "section": label,
                    "change": "changed",
                    "before": before_text,
                    "after": after_text,
                }
            )
    if not changes:
        changes.append({"section": "spec", "change": "unchanged", "before": "无结构变化", "after": "无结构变化"})
    return changes


def _decision_summary(before: Any, after: Any) -> tuple[str, str]:
    before_map = {
        item.get("question_id", ""): item.get("answer", "") for item in (before or []) if isinstance(item, dict)
    }
    after_map = {item.get("question_id", ""): item.get("answer", "") for item in (after or []) if isinstance(item, dict)}
    changed = [
        question_id
        for question_id in sorted(set(before_map) | set(after_map))
        if before_map.get(question_id) != after_map.get(question_id)
    ]
    if not changed:
        return _summarize(before), _summarize(after)
    return (
        "；".join(f"{question_id}: {before_map.get(question_id, '—')[:80]}" for question_id in changed),
        "；".join(f"{question_id}: {after_map.get(question_id, '—')[:80]}" for question_id in changed),
    )


def _summarize(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, list):
        return f"{len(value)} 项"
    if isinstance(value, dict):
        return f"{len(value)} 个字段"
    return str(value)[:120]


def format_markdown(requirement: dict[str, Any], spec: dict[str, Any]) -> str:
    lines = [
        f"# {spec.get('title', requirement.get('title', '需求规格'))}",
        "",
        f"- 状态：`{spec.get('status')}`",
        f"- 完整度：{spec.get('completeness', 0)}%",
        f"- 生成模式：`{spec.get('generation_mode', 'rules')}`",
        f"- 原始需求：{requirement.get('raw_text', '')}",
        "",
        "## 概述",
        "",
        str(spec.get("overview", "")),
        "",
        "## 角色",
        "",
    ]
    lines.extend(f"- {actor}" for actor in spec.get("actors", []))
    if spec.get("judgment", {}).get("findings"):
        lines.extend(["", "## 判断", ""])
        for item in spec["judgment"]["findings"]:
            refs = ", ".join(item.get("refs", []))
            lines.append(f"- **{item.get('kind')}** {item.get('summary')}（{refs}）")
    if spec.get("explanation"):
        lines.extend(["", "## 解释", ""])
        for item in spec["explanation"]:
            refs = ", ".join(item.get("refs", []))
            lines.append(f"- **{item.get('section')}** {item.get('why')}（{refs}）")
    lines.extend(["", "## 实体", "", "| 实体 | 资源 | 必填 | 字段 |", "| --- | --- | --- | --- |"])
    for entity in spec.get("entities", []):
        lines.append(
            f"| {entity['name']} | `{entity['resource']}` | {', '.join(entity.get('required', []))} | {', '.join(entity['fields'])} |"
        )
    lines.extend(["", "## 接口", "", "| 方法 | 路径 | 用途 | 契约 |", "| --- | --- | --- | --- |"])
    for interface in spec.get("interfaces", []):
        lines.append(
            f"| {interface['method']} | `{interface['path']}` | {interface['purpose']} | {interface.get('contract', '')} |"
        )
    lines.extend(["", "## 验收场景", ""])
    for index, scenario in enumerate(spec.get("scenarios", []), start=1):
        lines.extend(
            [
                f"### {index}. {scenario['title']}",
                "",
                f"- Given {scenario['given']}",
                f"- When {scenario['when']}",
                f"- Then {scenario['then']}",
                "",
            ]
        )
    if spec.get("checks"):
        lines.extend(["", "## 内容校验", ""])
        for item in spec["checks"]:
            lines.append(
                f"- {'通过' if item.get('passed') else '未通过'}：{item.get('label')}（{item.get('weight')} 分）"
            )
    if spec.get("conflicts"):
        lines.extend(["", "## 待确认冲突", ""])
        for item in spec["conflicts"]:
            lines.append(f"- **{item.get('kind')}** {item.get('summary')}（{', '.join(item.get('refs', []))}）")
    lines.extend(["", "## 问题决策", ""])
    if spec.get("decisions"):
        for item in spec["decisions"]:
            lines.append(f"- **{item['question']}** {item['answer']}")
    else:
        lines.append("- 尚未回答任何问题，规格保持草稿状态。")
    if spec.get("open_questions"):
        lines.extend(["", "## 待回答问题", ""])
        lines.extend(f"- {question}" for question in spec["open_questions"])
    lines.extend(["", "## 规格对照", ""])
    for source in spec.get("sources", []):
        lines.append(f"- {source['label']}：{', '.join(source['refs']) or '原需求'}")
    return "\n".join(lines).strip() + "\n"
