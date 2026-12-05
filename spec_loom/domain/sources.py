"""Stable, confirmation-scoped source references for model output."""

from __future__ import annotations

from typing import Any

from spec_loom.domain.compiler import split_sentences


def build_source_index(scope: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build IDs from the confirmed scope only, never from live records."""
    index: dict[str, dict[str, Any]] = {}
    for position, sentence in enumerate(split_sentences(scope.get("raw_text", "")), start=1):
        index[f"requirement:{position}"] = {
            "kind": "requirement",
            "label": f"原需求第 {position} 句",
            "content": sentence,
        }
    for question in scope.get("questions", []):
        if question.get("status") == "answered" and str(question.get("answer", "")).strip():
            index[f"answer:{question.get('id')}"] = {
                "kind": "answer",
                "label": f"回答 {question.get('id')}",
                "content": str(question.get("answer", "")),
            }
    version = scope.get("version_context")
    if isinstance(version, dict) and version.get("version"):
        index[f"spec:v{version['version']}"] = {
            "kind": "spec",
            "label": f"已确认版本 v{version['version']}",
            "content": version.get("summary", ""),
        }
    return index


def initially_sent_refs(scope: dict[str, Any]) -> set[str]:
    """Refs present in the first user message after the fixed truncation."""
    sent: set[str] = set()
    raw = str(scope.get("raw_text", ""))
    if len(raw) <= 8_000:
        sent.update(
            f"requirement:{position}"
            for position, _ in enumerate(split_sentences(raw), start=1)
        )
    for question in scope.get("questions", []):
        if question.get("status") == "answered" and str(question.get("answer", "")).strip():
            sent.add(f"answer:{question.get('id')}")
    version = scope.get("version_context")
    if isinstance(version, dict) and version.get("version"):
        sent.add(f"spec:v{version['version']}")
    return sent


def _add(problems: list[str], message: str) -> None:
    if message not in problems:
        problems.append(message)


def _check_refs(
    refs: Any,
    *,
    where: str,
    index: dict[str, dict[str, Any]],
    sent: set[str],
    required: bool,
    problems: list[str],
) -> None:
    if not isinstance(refs, list) or not refs:
        if required:
            _add(problems, f"{where} 缺少来源引用")
        return
    for ref in refs:
        if not isinstance(ref, str) or not ref.strip():
            _add(problems, f"{where} 含空来源引用")
            continue
        if ref not in index:
            _add(problems, f"{where} 来源不存在或越界: {ref}")
        elif ref not in sent:
            _add(problems, f"{where} 来源未实际发送给模型: {ref}")


def validate_source_refs(
    spec: dict[str, Any],
    index: dict[str, dict[str, Any]],
    sent: set[str],
) -> list[str]:
    """Validate every model-visible reference against the confirmed scope."""
    problems: list[str] = []
    judgment = spec.get("judgment") if isinstance(spec.get("judgment"), dict) else None
    if judgment is None:
        _add(problems, "规格缺少可展示的判断")
        findings = []
    else:
        findings = judgment.get("findings") if isinstance(judgment.get("findings"), list) else []
        if not findings:
            summary = str(judgment.get("summary", "")).strip()
            if not summary:
                _add(problems, "规格缺少可展示的判断")
            else:
                _check_refs(
                    judgment.get("refs"),
                    where="判断结论",
                    index=index,
                    sent=sent,
                    required=True,
                    problems=problems,
                )
    for position, finding in enumerate(findings, start=1):
        if not isinstance(finding, dict):
            _add(problems, f"判断 #{position} 不是对象")
            continue
        if not str(finding.get("summary", "")).strip():
            _add(problems, f"判断 #{position} 缺少结论")
        _check_refs(
            finding.get("refs"),
            where=f"判断 #{position}",
            index=index,
            sent=sent,
            required=True,
            problems=problems,
        )
    explanation = spec.get("explanation") if isinstance(spec.get("explanation"), list) else []
    if not explanation:
        _add(problems, "规格缺少可展示的解释")
    for position, item in enumerate(explanation, start=1):
        if not isinstance(item, dict):
            _add(problems, f"解释 #{position} 不是对象")
            continue
        if not str(item.get("why", "")).strip():
            _add(problems, f"解释 #{position} 缺少说明")
        _check_refs(
            item.get("refs"),
            where=f"解释 #{position}",
            index=index,
            sent=sent,
            required=True,
            problems=problems,
        )
    for entity in spec.get("entities", []) if isinstance(spec.get("entities"), list) else []:
        if not isinstance(entity, dict):
            continue
        entity_name = str(entity.get("name") or "未命名实体")
        entity_fields = entity.get("fields") if isinstance(entity.get("fields"), list) else []
        field_sources = entity.get("field_sources")
        if not isinstance(field_sources, dict):
            _add(problems, f"实体 {entity_name} 缺少字段来源映射")
            field_sources = {}
        elif not field_sources and entity_fields:
            _add(problems, f"实体 {entity_name} 缺少字段来源映射")
        for field in entity_fields:
            if field not in field_sources:
                _add(problems, f"字段 {field} 缺少来源引用")
        for field, refs in field_sources.items():
            _check_refs(
                refs,
                where=f"字段 {field}",
                index=index,
                sent=sent,
                required=True,
                problems=problems,
            )
        for position, condition in enumerate(entity.get("conditional_required") or [], start=1):
            _check_refs(
                condition.get("refs"),
                where=f"条件必填 #{position}",
                index=index,
                sent=sent,
                required=True,
                problems=problems,
            )
        for position, condition in enumerate(entity.get("conditional_unique") or [], start=1):
            _check_refs(
                condition.get("refs"),
                where=f"条件唯一 #{position}",
                index=index,
                sent=sent,
                required=True,
                problems=problems,
            )
    for position, interface in enumerate(spec.get("interfaces", []) if isinstance(spec.get("interfaces"), list) else [], start=1):
        if not isinstance(interface, dict):
            continue
        _check_refs(
            interface.get("refs"),
            where=f"接口 #{position}",
            index=index,
            sent=sent,
            required=True,
            problems=problems,
        )
    for position, scenario in enumerate(spec.get("scenarios", []) if isinstance(spec.get("scenarios"), list) else [], start=1):
        if not isinstance(scenario, dict):
            _add(problems, f"场景 #{position} 不是对象")
            continue
        _check_refs(
            scenario.get("refs"),
            where=f"场景 #{position}",
            index=index,
            sent=sent,
            required=True,
            problems=problems,
        )
    sources = spec.get("sources") if isinstance(spec.get("sources"), list) else []
    if not sources:
        _add(problems, "规格缺少来源对照")
    for position, source in enumerate(sources, start=1):
        if not isinstance(source, dict):
            _add(problems, f"来源对照 #{position} 不是对象")
            continue
        _check_refs(
            source.get("refs"),
            where=f"来源对照 #{position}",
            index=index,
            sent=sent,
            required=True,
            problems=problems,
        )
    return problems
