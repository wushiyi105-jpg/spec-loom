"""Application services for Spec Loom."""

from __future__ import annotations

import uuid
from typing import Any

from spec_loom.adapters.db import Store
from spec_loom.domain.compiler import build_questions, compile_spec, diff_specs, format_markdown
from spec_loom.domain.models import Question, Requirement, SpecVersion


class ValidationError(ValueError):
    """Raised when a requirement or answer cannot be accepted."""


class SpecService:
    def __init__(self, store: Store):
        self.store = store

    def create_requirement(self, title: str, raw_text: str, audience: str = "", constraints: str = "") -> Requirement:
        title = (title or "").strip()
        raw_text = (raw_text or "").strip()
        audience = (audience or "").strip()
        constraints = (constraints or "").strip()
        if not title:
            raise ValidationError("标题不能为空")
        if len(raw_text) < 10:
            raise ValidationError("原始需求至少需要 10 个字，才能生成可执行规格")
        if len(title) > 120:
            raise ValidationError("标题不能超过 120 个字")
        if len(raw_text) > 8000:
            raise ValidationError("原始需求不能超过 8000 个字")
        requirement_id = f"req_{uuid.uuid4().hex[:12]}"
        questions = build_questions(requirement_id, raw_text, audience, constraints)
        requirement = self.store.create_requirement(
            title,
            raw_text,
            audience,
            constraints,
            questions,
            requirement_id=requirement_id,
        )
        return requirement

    def get_requirement(self, requirement_id: str) -> Requirement | None:
        return self.store.get_requirement(requirement_id)

    def list_requirements(self) -> list[Requirement]:
        return self.store.list_requirements()

    def answer(self, requirement_id: str, question_id: str, answer: str) -> Requirement:
        answer = (answer or "").strip()
        if len(answer) < 2:
            raise ValidationError("回答至少需要 2 个字")
        if len(answer) > 2000:
            raise ValidationError("回答不能超过 2000 个字")
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        if not any(item.id == question_id for item in requirement.questions):
            raise KeyError(question_id)
        if not self.store.answer_question(requirement_id, question_id, answer):
            raise KeyError(question_id)
        updated = self.store.get_requirement(requirement_id)
        assert updated is not None
        return updated

    def generate(self, requirement_id: str) -> SpecVersion:
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        questions = [item.to_dict() for item in requirement.questions]
        spec = compile_spec(requirement.to_dict(), questions)
        saved = self.store.save_spec(requirement_id, spec)
        self.store.set_status(requirement_id, spec["status"])
        return saved

    def latest_spec(self, requirement_id: str) -> SpecVersion | None:
        return self.store.get_spec(requirement_id)

    def specs(self, requirement_id: str) -> list[SpecVersion]:
        return self.store.list_specs(requirement_id)

    def compare(self, requirement_id: str) -> dict[str, Any]:
        versions = self.store.list_specs(requirement_id)
        if not versions:
            return {"current": None, "previous": None, "changes": []}
        current = versions[0]
        previous = versions[1] if len(versions) > 1 else None
        return {
            "current": current,
            "previous": previous,
            "changes": diff_specs(previous.spec if previous else None, current.spec),
        }

    def export_json(self, requirement_id: str) -> dict[str, Any]:
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        latest = self.store.get_spec(requirement_id)
        return {
            "requirement": requirement.to_dict(),
            "spec": latest.spec if latest else None,
            "spec_version": latest.version if latest else 0,
            "versions": [
                {"version": item.version, "created_at": item.created_at} for item in self.store.list_specs(requirement_id)
            ],
        }

    def export_markdown(self, requirement_id: str) -> str:
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        latest = self.store.get_spec(requirement_id)
        spec = latest.spec if latest else compile_spec(requirement.to_dict(), [q.to_dict() for q in requirement.questions])
        return format_markdown(requirement.to_dict(), spec)

    def sample(self) -> Requirement:
        existing = [item for item in self.store.list_requirements() if item.title == "客户退款申请工作台"]
        if existing:
            return existing[0]
        title = "客户退款申请工作台"
        raw_text = (
            "客服需要在一个工作台里创建客户退款申请，填写客户、订单号、退款金额和原因。"
            "财务审核员可以查看全部申请并批准或驳回，客服只能查看自己创建的申请。"
            "提交成功后状态为待审核；驳回必须填写审核意见。列表支持按状态筛选。"
        )
        audience = "客服,财务审核员"
        constraints = "退款金额不能超过订单金额；审批操作需要保留审计记录；列表首屏在 500ms 内返回。"
        requirement = self.create_requirement(title, raw_text, audience, constraints)
        answers = {
            "q1": "客服可以创建并查看自己的申请；财务审核员可以查看全部申请并批准或驳回；其他角色无权访问。",
            "q2": "必填字段为订单号、退款金额、退款原因；申请 id 由系统生成，订单号在未关闭申请中唯一。",
            "q3": "成功返回 201 和申请 id；空列表返回 200 和空数组；重复提交返回 409 和已有申请 id。",
            "q4": "金额缺失或超过订单金额返回 422；驳回未填审核意见返回 422；无权限返回 403。",
            "q5": "审批动作写入审计记录；列表支持导出 CSV；审批结果通知客服。",
            "q6": "列表首屏 500ms 内返回，单页最多 50 条，审批接口可用性目标 99.9%。",
        }
        for question_id, answer in answers.items():
            self.answer(requirement.id, question_id, answer)
        self.generate(requirement.id)
        self.answer(requirement.id, "q4", "金额缺失或超过订单金额返回 422；驳回未填审核意见返回 422；无权限返回 403；重复订单号返回 409。")
        self.generate(requirement.id)
        return self.store.get_requirement(requirement.id)  # type: ignore[return-value]


def question_to_dict(question: Question) -> dict[str, Any]:
    return question.to_dict()
