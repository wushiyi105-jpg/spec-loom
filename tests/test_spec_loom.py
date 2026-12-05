from __future__ import annotations

import pytest

from spec_loom.adapters.db import Store
from spec_loom.app.service import SpecService, ValidationError
from spec_loom.domain.compiler import build_questions, compile_spec, diff_specs, extract_actors, extract_entities
from spec_loom.iface.web import create_app
from fastapi.testclient import TestClient


@pytest.fixture()
def store(tmp_path):
    value = Store(tmp_path / "spec_loom.db")
    value.init()
    return value


@pytest.fixture()
def service(store):
    return SpecService(store)


@pytest.fixture()
def client(store):
    return TestClient(create_app(store=store))


@pytest.fixture()
def sample(service):
    return service.create_requirement(
        "客户退款申请工作台",
        "客服创建客户退款申请，填写订单号、退款金额和原因。财务审核员可以批准或驳回，客服只能查看自己的申请。",
        "客服,财务审核员",
        "退款金额不能超过订单金额；审批需要审计记录。",
    )


def answered_requirement(service, requirement):
    answers = {
        "q1": "客服可以创建并查看自己的申请；财务审核员可以查看全部并审批。",
        "q2": "必填订单号、退款金额和原因；申请 id 由系统生成。",
        "q3": "成功返回 201；空列表返回 200 空数组；重复提交返回 409。",
        "q4": "金额超过订单金额返回 422；驳回未填意见返回 422。",
        "q5": "审批写审计记录，并通知客服。",
        "q6": "列表 500ms 内返回，单页最多 50 条。",
    }
    for question_id, answer in answers.items():
        service.answer(requirement.id, question_id, answer)
    return service.get_requirement(requirement.id)


def test_extract_actors_and_entities():
    text = "客服提交客户退款申请，填写订单，财务审核员批准，系统记录审计。"
    assert "客服" in extract_actors(text)
    assert "财务审核员" in extract_actors(text)
    entities = extract_entities("客户退款申请工作台", text)
    assert "退款申请" in entities
    assert "订单" in entities


def test_compile_ready_spec_has_entities_interfaces_scenarios(sample, service):
    requirement = answered_requirement(service, sample)
    questions = [item.to_dict() for item in requirement.questions]
    spec = compile_spec(requirement.to_dict(), questions)
    assert spec["status"] == "ready"
    assert spec["completeness"] == 100
    assert any(entity["resource"] == "refunds" for entity in spec["entities"])
    assert any(item["method"] == "POST" for item in spec["interfaces"])
    assert any("body 必填" in item["contract"] for item in spec["interfaces"])
    assert all(entity["required"] for entity in spec["entities"])
    assert {item["name"] for item in spec["scenarios"]} == {
        "happy_path",
        "missing_required",
        "duplicate_request",
        "forbidden",
    }
    assert len(spec["decisions"]) == 6
    assert spec["sources"]


def test_compile_draft_keeps_open_questions(service):
    requirement = service.create_requirement("导出报表", "运营需要导出订单报表，支持按日期筛选。")
    spec = compile_spec(requirement.to_dict(), [item.to_dict() for item in requirement.questions])
    assert spec["status"] == "draft"
    assert spec["open_questions"]
    assert spec["completeness"] < 100


def test_build_questions_adds_notification_and_export():
    questions = build_questions("req_test", "导出订单并发送通知给财务。", "", "")
    prompts = [item["prompt"] for item in questions]
    assert any("通知" in prompt for prompt in prompts)
    assert any("导出" in prompt for prompt in prompts)


def test_diff_reports_created_and_changed(service, sample):
    first = compile_spec(sample.to_dict(), [item.to_dict() for item in sample.questions])
    created = diff_specs(None, first)
    assert created[0]["change"] == "created"
    changed = dict(first)
    changed["status"] = "ready"
    changes = diff_specs(first, changed)
    assert any(item["section"] == "状态" for item in changes)


def test_service_versions_compare_and_exports(service, sample):
    answered = answered_requirement(service, sample)
    first = service.generate(sample.id)
    assert first.version == 1
    assert first.spec["status"] == "ready"
    service.answer(sample.id, "q4", "金额缺失返回 422；重复订单号返回 409；无权限返回 403。")
    second = service.generate(sample.id)
    assert second.version == 2
    comparison = service.compare(sample.id)
    assert comparison["current"].version == 2
    assert comparison["previous"].version == 1
    decision_change = next(item for item in comparison["changes"] if item["section"] == "问题决策")
    assert "q4" in decision_change["before"]
    assert "q4" in decision_change["after"]
    assert "重复订单号" in decision_change["after"]
    markdown = service.export_markdown(sample.id)
    assert "# 客户退款申请工作台" in markdown
    assert "| 方法 | 路径 | 用途 | 契约 |" in markdown
    exported = service.export_json(sample.id)
    assert exported["spec_version"] == 2
    assert exported["requirement"]["id"] == sample.id
    assert answered.id == sample.id


def test_service_rejects_short_requirement(service):
    with pytest.raises(ValidationError):
        service.create_requirement("太短", "不够十个字")


def test_web_landing_and_api_flow(client):
    landing = client.get("/")
    assert landing.status_code == 200
    assert "Spec Loom" in landing.text

    created = client.post(
        "/api/requirements",
        json={
            "title": "退款申请",
            "raw_text": "客服创建退款申请，填写订单号和金额，财务审核员审批。",
            "audience": "客服,财务审核员",
            "constraints": "金额不能超过订单金额。",
        },
    )
    assert created.status_code == 201
    payload = created.json()
    requirement_id = payload["id"]
    assert len(payload["questions"]) >= 6

    for question in payload["questions"]:
        response = client.post(
            f"/api/requirements/{requirement_id}/answers",
            json={"question_id": question["id"], "answer": "按已确认规则执行，返回明确状态码。"},
        )
        assert response.status_code == 200

    generated = client.post(f"/api/requirements/{requirement_id}/spec")
    assert generated.status_code == 201
    spec = generated.json()["spec"]
    assert spec["status"] == "ready"

    page = client.get(f"/app/requirements/{requirement_id}")
    assert page.status_code == 200
    assert "可执行规格" in page.text
    assert "验收场景" in page.text

    compare = client.get(f"/app/requirements/{requirement_id}/compare")
    assert compare.status_code == 200
    assert "版本对照" in compare.text

    markdown = client.get(f"/app/requirements/{requirement_id}/export.md")
    assert markdown.status_code == 200
    assert "## 接口" in markdown.text

    exported = client.get(f"/api/requirements/{requirement_id}/export.json")
    assert exported.status_code == 200
    assert exported.json()["spec_version"] == 1


def test_web_form_validation_and_404(client):
    bad = client.post("/app/requirements", data={"title": "短", "raw_text": "太短"})
    assert bad.status_code == 400
    assert "至少需要 10 个字" in bad.text
    assert client.get("/app/requirements/req_missing").status_code == 404
    assert client.get("/api/requirements/req_missing/spec").status_code == 404


def test_store_persists_across_instances(tmp_path, service, sample):
    answered_requirement(service, sample)
    service.generate(sample.id)
    reopened = Store(tmp_path / "spec_loom.db")
    reopened.init()
    reloaded = reopened.get_requirement(sample.id)
    assert reloaded is not None
    assert reloaded.title == sample.title
    assert len(reloaded.questions) == 6
    assert reloaded.latest_spec is not None


def test_old_version_stays_unchanged_after_new_generation(service, sample):
    answered_requirement(service, sample)
    first = service.generate(sample.id)
    first_overview = first.spec["overview"]
    service.answer(sample.id, "q4", "金额缺失返回 422；重复订单号返回 409；无权限返回 403。")
    second = service.generate(sample.id)
    old = service.store.get_spec(sample.id, first.version)
    assert old is not None
    assert old.spec["overview"] == first_overview
    assert second.version == first.version + 1


def test_export_without_generated_spec_uses_preview(service):
    requirement = service.create_requirement("导出预览", "运营需要查看退款申请列表，并支持按状态筛选。")
    markdown = service.export_markdown(requirement.id)
    assert "`draft`" in markdown
    assert "## 接口" in markdown
    assert "## 待回答问题" in markdown


def test_api_unknown_question_and_invalid_payload(client, sample):
    invalid = client.post("/api/requirements", json={"title": "短", "raw_text": "太短"})
    assert invalid.status_code == 422
    missing = client.post(
        f"/api/requirements/{sample.id}/answers",
        json={"question_id": "q999", "answer": "不存在的回答"},
    )
    assert missing.status_code == 404
