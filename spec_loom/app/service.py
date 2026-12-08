"""Application services for Spec Loom."""

from __future__ import annotations

import uuid
from typing import Any

from spec_loom.domain.compiler import build_questions, compile_spec, diff_specs, format_markdown
from spec_loom.domain.models import Question, Requirement, SpecVersion
from spec_loom.ports import StorePort, ValidationError


DEFAULT_SETTINGS = {
    "display_name": "本地用户",
    "role": "产品负责人",
    "author_name": "shiyi",
    "author_contact": "18384198104",
    "export_format": "markdown",
}


class SpecService:
    def __init__(self, store: StorePort):
        self.store = store
        for key, value in DEFAULT_SETTINGS.items():
            if not self.store.get_setting(key):
                self.store.set_setting(key, value)

    def settings(self) -> dict[str, str]:
        values = dict(DEFAULT_SETTINGS)
        values.update(self.store.get_settings())
        return values

    def save_profile(self, display_name: str, role: str, author_name: str, author_contact: str) -> None:
        display_name = (display_name or "").strip()
        role = (role or "").strip()
        author_name = (author_name or "").strip()
        author_contact = (author_contact or "").strip()
        if not display_name or len(display_name) > 80:
            raise ValidationError("显示名称需要 1—80 个字")
        if len(role) > 80:
            raise ValidationError("角色不能超过 80 个字")
        if not author_name or len(author_name) > 80:
            raise ValidationError("作者名需要 1—80 个字")
        if len(author_contact) > 80:
            raise ValidationError("联系方式不能超过 80 个字")
        self.store.set_setting("display_name", display_name)
        self.store.set_setting("role", role)
        self.store.set_setting("author_name", author_name)
        self.store.set_setting("author_contact", author_contact)

    def save_defaults(self, export_format: str) -> None:
        if export_format not in {"markdown", "json"}:
            raise ValidationError("默认导出只支持 Markdown 或 JSON")
        self.store.set_setting("export_format", export_format)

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

    def preview_rules(self, requirement_id: str) -> dict[str, Any]:
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        return compile_spec(requirement.to_dict(), [item.to_dict() for item in requirement.questions])

    def generate(self, requirement_id: str) -> SpecVersion:
        """Internal rule-compiler fixture used by tests and legacy repair tools.

        The web and API entry points never call this to create a formal version.
        Formal versions are written only by AssistantService.save_version after a
        model task and an explicit user save confirmation.
        """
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
        if latest is None or latest.spec.get("generation_mode") != "model":
            raise ValidationError("尚未生成正式规格：规则编译只提供预览，请先在 AI 助手页由模型生成并确认保存")
        settings = self.settings()
        return {
            "requirement": requirement.to_dict(),
            "spec": latest.spec,
            "spec_version": latest.version,
            "author": {
                "name": settings["author_name"],
                "contact": settings["author_contact"],
                "display_name": settings["display_name"],
            },
            "versions": [
                {"version": item.version, "created_at": item.created_at} for item in self.store.list_specs(requirement_id)
            ],
        }

    def export_markdown(self, requirement_id: str) -> str:
        requirement = self.store.get_requirement(requirement_id)
        if requirement is None:
            raise KeyError(requirement_id)
        latest = self.store.get_spec(requirement_id)
        if latest is None or latest.spec.get("generation_mode") != "model":
            raise ValidationError("尚未生成正式规格：规则编译只提供预览，请先在 AI 助手页由模型生成并确认保存")
        spec = latest.spec
        body = format_markdown(requirement.to_dict(), spec)
        settings = self.settings()
        body += (
            f"\n\n---\n\n生成模式：`{spec.get('generation_mode', 'rules')}` · "
            f"作者：{settings['author_name']} · 联系方式：{settings['author_contact']}\n"
        )
        return body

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
        return self.store.get_requirement(requirement.id)  # type: ignore[return-value]


def question_to_dict(question: Question) -> dict[str, Any]:
    return question.to_dict()
