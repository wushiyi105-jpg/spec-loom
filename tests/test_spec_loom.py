from __future__ import annotations

import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from spec_loom.adapters.crypto import SecretBox
from spec_loom.adapters.db import Store
from spec_loom.adapters.model_api import OpenAICompatibleClient, ScriptedModel
from spec_loom.app.assistant import AssistantService
from spec_loom.app.service import SpecService, ValidationError
from spec_loom.domain.compiler import build_questions, compile_spec, diff_specs, extract_actors, extract_entities
from spec_loom.domain.contract import parse_answer_contract
from spec_loom.iface.web import create_app
from spec_loom.ports import Conflict, ModelFailure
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
        "q4": "金额超过订单金额返回 422；驳回未填意见返回 422；无权限返回 403。",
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
    assert {item["name"] for item in spec["scenarios"]} >= {
        "happy_path",
        "missing_required",
        "duplicate_request",
        "forbidden",
    }
    assert any(item["name"] == "reject_without_note" for item in spec["scenarios"])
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
    with pytest.raises(ValidationError, match="尚未生成正式规格"):
        service.export_markdown(sample.id)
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

    answers = {
        "q1": "客服可以创建并查看自己的申请；财务审核员可以查看全部并审批。",
        "q2": "必填订单号、退款金额和原因；订单号唯一。",
        "q3": "成功返回 201；重复提交返回 409。",
        "q4": "金额缺失返回 422；无权限返回 403。",
        "q5": "审批写入审计记录。",
        "q6": "列表 500ms 内返回，单页最多 50 条。",
    }
    for question in payload["questions"]:
        answer = answers.get(question["id"], "按已确认规则执行，返回明确状态码。")
        response = client.post(
            f"/api/requirements/{requirement_id}/answers",
            json={"question_id": question["id"], "answer": answer},
        )
        assert response.status_code == 200

    generated = client.post(f"/api/requirements/{requirement_id}/spec")
    assert generated.status_code == 409
    assert "规则编译只提供预览" in generated.json()["detail"]
    rule_form = client.post(f"/app/requirements/{requirement_id}/generate")
    assert rule_form.status_code == 409
    assert "规则生成不保存正式版本" in rule_form.text
    assert client.get(f"/api/requirements/{requirement_id}/spec").status_code == 404

    page = client.get(f"/app/requirements/{requirement_id}")
    assert page.status_code == 200
    assert "可执行规格" in page.text
    assert "这只是规则预览" in page.text
    assert "规则生成新版本" not in page.text

    compare = client.get(f"/app/requirements/{requirement_id}/compare")
    assert compare.status_code == 200
    assert "版本对照" in compare.text

    markdown = client.get(f"/app/requirements/{requirement_id}/export.md")
    assert markdown.status_code == 409
    assert "规则编译只提供预览" in markdown.json()["detail"]

    exported = client.get(f"/api/requirements/{requirement_id}/export.json")
    assert exported.status_code == 409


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


def test_export_without_model_spec_is_blocked(service):
    requirement = service.create_requirement("导出预览", "运营需要查看退款申请列表，并支持按状态筛选。")
    with pytest.raises(ValidationError, match="尚未生成正式规格"):
        service.export_markdown(requirement.id)
    with pytest.raises(ValidationError, match="尚未生成正式规格"):
        service.export_json(requirement.id)


def test_api_unknown_question_and_invalid_payload(client, sample):
    invalid = client.post("/api/requirements", json={"title": "短", "raw_text": "太短"})
    assert invalid.status_code == 422
    missing = client.post(
        f"/api/requirements/{sample.id}/answers",
        json={"question_id": "q999", "answer": "不存在的回答"},
    )
    assert missing.status_code == 404

def _model_draft(requirement, questions, *, findings=None, explanation=None, sources=None):
    spec = compile_spec(requirement.to_dict(), [item.to_dict() for item in questions])
    draft = {
        "actors": spec["actors"],
        "overview": spec["overview"],
        "entities": spec["entities"],
        "interfaces": spec["interfaces"],
        "scenarios": spec["scenarios"],
    }
    if explanation is None:
        explanation = [
            {
                "section": "entities",
                "why": "实体字段来自已确认的需求与回答。",
                "refs": ["requirement:1"],
                "confirmed": True,
            }
        ]
    return {
        "judgment": {
            "summary": "未发现需要确认的缺口",
            "refs": ["requirement:1"],
            "findings": findings or [],
        },
        "explanation": explanation,
        "draft": draft,
        "sources": sources or spec["sources"],
        "tool_request": None,
        "next_action": "返回可编辑草稿",
        "needs_review": False,
    }


def _configure_ai(client, base_url="http://127.0.0.1:9/v1", model="synthetic", key="sk-test-1234"):
    response = client.post(
        "/app/settings/ai",
        data={"base_url": base_url, "model": model, "api_key": key},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_q2_answers_change_contract_and_old_version_stays(service):
    requirement = service.create_requirement(
        "退款申请",
        "客服创建退款申请，填写订单号和退款金额，财务审核员审批。",
        "客服,财务审核员",
        "审批需要审计记录。",
    )
    service.answer(requirement.id, "q2", "必填订单号、退款金额；订单号唯一。")
    first = service.generate(requirement.id)
    first_post = next(item for item in first.spec["interfaces"] if item["method"] == "POST")
    assert "order_no" in first_post["contract"]
    assert "amount" in first_post["contract"]
    assert "reason" not in first_post["contract"]

    service.answer(requirement.id, "q2", "必填订单号、退款金额、退款原因；订单号唯一。")
    second = service.generate(requirement.id)
    second_post = next(item for item in second.spec["interfaces"] if item["method"] == "POST")
    assert "reason" in second_post["contract"]
    assert second.version == first.version + 1
    old = service.store.get_spec(requirement.id, first.version)
    assert old.spec["interfaces"] == first.spec["interfaces"]


def test_all_answers_alone_do_not_reach_100(service):
    requirement = service.create_requirement("退款申请", "客服创建退款申请，填写订单号和金额。", "客服", "")
    for question in requirement.questions:
        service.answer(requirement.id, question.id, "按已确认规则执行，返回明确状态码。")
    loaded = service.get_requirement(requirement.id)
    spec = compile_spec(loaded.to_dict(), [item.to_dict() for item in loaded.questions])
    assert spec["answered_count"] == 6
    assert spec["completeness"] < 100
    assert spec["status"] == "draft"
    assert any(item["key"] == "answer_fields" and not item["passed"] for item in spec["checks"])


def test_store_migrates_legacy_sqlite_without_losing_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE requirements (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, raw_text TEXT NOT NULL,
          audience TEXT NOT NULL DEFAULT '', constraints TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE questions (
          id TEXT NOT NULL, requirement_id TEXT NOT NULL, prompt TEXT NOT NULL,
          rationale TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
          answer TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(requirement_id, id)
        );
        CREATE TABLE specs (
          id TEXT PRIMARY KEY, requirement_id TEXT NOT NULL, version INTEGER NOT NULL,
          spec_json TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(requirement_id, version)
        );
        INSERT INTO requirements VALUES('req_legacy','旧需求','这是迁移前的原始需求。','客服','','draft','2026-12-01','2026-12-01');
        INSERT INTO questions VALUES('q1','req_legacy','旧问题','旧理由','answered','旧回答',1,'2026-12-01');
        """
    )
    connection.commit()
    connection.close()
    store = Store(db_path)
    store.init()
    loaded = store.get_requirement("req_legacy")
    assert loaded is not None
    assert loaded.title == "旧需求"
    assert loaded.questions[0].answer == "旧回答"
    assert store.get_ai_config() is None


def test_ai_config_is_encrypted_and_saving_does_not_call_model(tmp_path, store):
    scripted = ScriptedModel([])
    client = TestClient(create_app(store=store, secrets=SecretBox(tmp_path / "secret.key"), model=scripted))
    _configure_ai(client)
    assert scripted.calls == []
    raw = store.get_ai_config(with_secret=True)
    assert raw is not None
    assert raw["key_ciphertext"] != "sk-test-1234"
    assert raw["key_last4"] == "1234"
    assert SecretBox(tmp_path / "secret.key").decrypt(raw["key_ciphertext"]) == "sk-test-1234"
    assert store.get_ai_config()["key_ciphertext"] == ""


def test_assistant_four_capabilities_tool_planning_and_save(tmp_path, store, service):
    requirement = answered_requirement(
        service,
        service.create_requirement(
            "客户退款申请工作台",
            "客服创建客户退款申请，填写订单号、退款金额和原因。财务审核员可以批准或驳回，客服只能查看自己的申请。",
            "客服,财务审核员",
            "退款金额不能超过订单金额；审批需要审计记录。",
        ),
    )
    questions = requirement.questions
    draft = _model_draft(
        requirement,
        questions,
        findings=[
            {
                "kind": "dependency",
                "summary": "退款金额校验依赖订单金额",
                "refs": ["requirement:1", "answer:q4"],
                "needs_confirmation": False,
            }
        ],
        explanation=[
            {
                "section": "entities",
                "why": "订单号是退款申请的业务唯一键",
                "refs": ["answer:q2"],
                "confirmed": True,
            }
        ],
    )
    first = {
        "judgment": {"findings": []},
        "explanation": [],
        "draft": {},
        "tool_request": {"name": "read_answers", "arguments": {}},
        "next_action": "读取已回答问题",
        "needs_review": False,
    }
    scripted = ScriptedModel([json.dumps(first), json.dumps(draft)])
    client = TestClient(create_app(store=store, secrets=SecretBox(tmp_path / "secret.key"), model=scripted))
    _configure_ai(client)
    preview = client.post(
        f"/app/requirements/{requirement.id}/assistant",
        data={"goal": "核对退款契约", "include_version": "1"},
        follow_redirects=False,
    )
    assert preview.status_code == 303
    task_id = preview.headers["location"].rsplit("/", 1)[-1]
    page = client.get(f"/app/assistant/{task_id}")
    assert page.status_code == 200
    assert "确认发送范围" in page.text
    confirmed = client.post(f"/app/assistant/{task_id}/confirm", follow_redirects=False)
    assert confirmed.status_code == 303
    task = store.get_task(task_id)
    assert task["status"] == "succeeded"
    assert task["calls_used"] == 2
    assert task["trace"][0]["sent"] is True
    assert "answer:q1" in scripted.calls[1][-1]["content"]
    assert task["result"]["spec"]["generation_mode"] == "model"
    assert task["result"]["spec"]["judgment"]["findings"][0]["kind"] == "dependency"
    assert task["result"]["spec"]["explanation"][0]["refs"] == ["answer:q2"]
    assert len(store.list_raw_responses(task_id)) == 2

    before = len(service.specs(requirement.id))
    saved = client.post(
        f"/app/assistant/{task_id}/save",
        data={"spec_json": json.dumps(task["result"]["spec"], ensure_ascii=False)},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert len(service.specs(requirement.id)) == before + 1
    assert store.get_task(task_id)["status"] == "saved"


def test_assistant_rejects_changed_config_and_records_failure(tmp_path, store, service):
    requirement = answered_requirement(
        service,
        service.create_requirement(
            "客户退款申请工作台",
            "客服创建客户退款申请，填写订单号、退款金额和原因。财务审核员批准或驳回。",
            "客服,财务审核员",
            "审批需要审计记录。",
        ),
    )
    first = {"draft": {}, "tool_request": {"name": "read_answers", "arguments": {}}, "next_action": "读取回答", "needs_review": False}
    scripted = ScriptedModel([json.dumps(first), "not-json"])
    client = TestClient(create_app(store=store, secrets=SecretBox(tmp_path / "secret.key"), model=scripted))
    _configure_ai(client)
    preview = client.post(
        f"/app/requirements/{requirement.id}/assistant",
        data={"goal": "检查", "include_version": "1"},
        follow_redirects=False,
    )
    task_id = preview.headers["location"].rsplit("/", 1)[-1]
    store.save_ai_config(
        base_url="http://127.0.0.1:9/v1",
        model="changed-model",
        key_ciphertext=store.get_ai_config(with_secret=True)["key_ciphertext"],
        key_last4="1234",
        now="2026-12-05T00:00:00+08:00",
    )
    conflict = client.post(f"/api/assistant/{task_id}/confirm")
    assert conflict.status_code == 409

    # A fresh preview uses the new snapshot, but the model returns invalid JSON.
    preview2 = client.post(
        f"/app/requirements/{requirement.id}/assistant",
        data={"goal": "检查", "include_version": "1"},
        follow_redirects=False,
    )
    task2 = preview2.headers["location"].rsplit("/", 1)[-1]
    client.post(f"/app/assistant/{task2}/confirm", follow_redirects=False)
    failed = store.get_task(task2)
    assert failed["status"] in {"partial", "failed"}
    assert "JSON" in failed["error"]


def test_assistant_can_be_cancelled_before_send(tmp_path, store, service):
    requirement = answered_requirement(
        service,
        service.create_requirement(
            "退款申请",
            "客服创建退款申请，填写订单号、退款金额和原因。",
            "客服",
            "审批需要审计记录。",
        ),
    )
    scripted = ScriptedModel([])
    client = TestClient(create_app(store=store, secrets=SecretBox(tmp_path / "secret.key"), model=scripted))
    _configure_ai(client)
    preview = client.post(
        f"/app/requirements/{requirement.id}/assistant",
        data={"goal": "稍后运行", "include_version": "1"},
        follow_redirects=False,
    )
    task_id = preview.headers["location"].rsplit("/", 1)[-1]
    client.post(f"/app/assistant/{task_id}/cancel", follow_redirects=False)
    assert store.get_task(task_id)["status"] == "cancelled"
    assert scripted.calls == []


def test_profile_settings_and_default_export_gate(client, service, sample):
    service.save_profile("罗总", "产品负责人", "shiyi", "18384198104")
    service.save_defaults("json")
    exported = client.get(f"/app/requirements/{sample.id}/export")
    assert exported.status_code == 409
    assert "规则编译只提供预览" in exported.json()["detail"]
    for path in ("/app/profile", "/app/settings", "/app/settings/ai", "/app/assistant", "/help"):
        assert client.get(path).status_code == 200


def test_web_pages_show_empty_error_and_processing_states(client, sample):
    empty = client.get("/app/assistant")
    assert "还没有助手任务" in empty.text
    missing = client.get("/app/requirements/req_missing")
    assert missing.status_code == 404
    assert "需求不存在" in missing.text
    task_page = client.get("/app/assistant/ait_missing")
    assert task_page.status_code == 404
    assert "任务不存在" in task_page.text


def test_duplicate_409_does_not_conflict_with_empty_list_200(sample, service):
    requirement = answered_requirement(service, sample)
    service.answer(requirement.id, "q4", "金额超过订单金额返回 422；驳回未填审核意见返回 422；无权限返回 403；重复订单号返回 409。")
    current = service.get_requirement(requirement.id)
    spec = compile_spec(current.to_dict(), [item.to_dict() for item in current.questions])
    assert spec["completeness"] == 100
    assert spec["status"] == "ready"
    assert spec["conflicts"] == []



def test_model_client_maps_auth_error_and_timeout():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if "unauthorized" in self.path:
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"unauthorized"}')
                return
            if "forbidden" in self.path:
                self.send_response(403)
                self.end_headers()
                return
            time.sleep(1)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"late"}}]}')

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        client = OpenAICompatibleClient(timeout=1)
        for path, category in (("unauthorized", "auth"), ("forbidden", "auth")):
            with pytest.raises(ModelFailure) as failure:
                client.complete(f"{base}/{path}", "sk-test", "test-model", [])
            assert failure.value.category == category
        with pytest.raises(ModelFailure) as timeout:
            OpenAICompatibleClient(timeout=0.2).complete(f"{base}/slow", "sk-test", "test-model", [])
        assert timeout.value.category == "timeout"
    finally:
        server.shutdown()
        server.server_close()


def test_conflicting_answers_block_ready(sample, service):
    requirement = answered_requirement(service, sample)
    service.answer(requirement.id, "q2", "订单号可选；退款金额和原因必填；申请 id 由系统生成。")
    service.answer(requirement.id, "q4", "订单号必须填写，缺失返回 422；无权限返回 403。")
    current = service.get_requirement(requirement.id)
    spec = compile_spec(current.to_dict(), [item.to_dict() for item in current.questions])
    assert spec["status"] == "draft"
    assert spec["completeness"] < 100
    assert any(item.get("field") == "order_no" for item in spec["conflicts"])

def _direct_assistant(store, secret_path, model):
    service = SpecService(store)
    return AssistantService(store, service, SecretBox(secret_path), model)


def _configure_store_ai(store, secret_path, key="sk-test-1234", base_url="http://127.0.0.1:9/v1", model="synthetic"):
    box = SecretBox(secret_path)
    store.save_ai_config(
        base_url=base_url,
        model=model,
        key_ciphertext=box.encrypt(key),
        key_last4=key[-4:],
        now="2026-12-05T00:00:00+08:00",
    )
    return box


def _requirement_for_model(service):
    return answered_requirement(
        service,
        service.create_requirement(
            "客户退款申请工作台",
            "客服创建客户退款申请，填写订单号、退款金额和原因。财务审核员可以批准或驳回，客服只能查看自己的申请。",
            "客服,财务审核员",
            "退款金额不能超过订单金额；审批需要审计记录。",
        ),
    )


def test_model_saved_specs_are_distinct_and_only_they_export(tmp_path, store, service):
    _configure_store_ai(store, tmp_path / "secret.key")
    overviews = ["模型方案 A：先校验订单金额，再写审计。", "模型方案 B：先创建申请，再异步写审计。"]
    exported = []
    for overview in overviews:
        requirement = _requirement_for_model(service)
        plan = _model_draft(requirement, requirement.questions)
        plan["draft"]["overview"] = overview
        assistant = _direct_assistant(
            store,
            tmp_path / "secret.key",
            ScriptedModel([json.dumps(plan, ensure_ascii=False)]),
        )
        task = assistant.confirm(assistant.preview(requirement.id, "生成正式规格", True)["id"])
        assert task["status"] == "succeeded"
        saved = assistant.save_version(task["id"], json.dumps(task["result"]["spec"], ensure_ascii=False))
        assert saved["result"]["saved_spec"]["version"] == 1
        markdown = service.export_markdown(requirement.id)
        assert overview in markdown
        payload = service.export_json(requirement.id)
        assert payload["spec"]["generation_mode"] == "model"
        exported.append(payload["spec"]["overview"])
    assert exported == overviews


def test_conditional_contract_keeps_reject_note_conditional(service, sample):
    requirement = answered_requirement(service, sample)
    questions = [item.to_dict() for item in requirement.questions]
    contract = parse_answer_contract(questions)
    assert "review_note" not in contract["required"]
    assert contract["conditional_required"] == [
        {"field": "review_note", "when": "驳回", "refs": ["answer:q4"]}
    ]
    spec = compile_spec(requirement.to_dict(), questions)
    primary = spec["entities"][0]
    assert "review_note" not in primary["required"]
    post = next(item for item in spec["interfaces"] if item["method"] == "POST")
    assert "驳回时 review_note 必填" in post["contract"]
    assert spec["status"] == "ready"
    assert spec["completeness"] == 100


def test_conditional_unique_is_not_global(service):
    requirement = service.create_requirement(
        "退款申请",
        "客服创建退款申请，填写订单号、退款金额和原因。",
        "客服",
        "审批需要审计记录。",
    )
    service.answer(requirement.id, "q2", "必填订单号、退款金额和原因；订单号在未关闭申请中唯一。")
    loaded = service.get_requirement(requirement.id)
    contract = parse_answer_contract([item.to_dict() for item in loaded.questions])
    assert contract["unique"] == []
    assert contract["conditional_unique"] == [
        {"fields": ["order_no"], "when": "未关闭申请", "refs": ["answer:q2"]}
    ]
    spec = compile_spec(loaded.to_dict(), [item.to_dict() for item in loaded.questions])
    post = next(item for item in spec["interfaces"] if item["method"] == "POST")
    assert "订单号在未关闭申请中唯一" in post["contract"]


def test_save_recomputes_content_checks_and_rejects_fake_ready(tmp_path, store, service):
    requirement = _requirement_for_model(service)
    draft = _model_draft(requirement, requirement.questions)
    scripted = ScriptedModel([json.dumps(draft)])
    assistant = _direct_assistant(store, tmp_path / "secret.key", scripted)
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.preview(requirement.id, "核对", True)
    task = assistant.confirm(task["id"])
    assert task["status"] == "succeeded"

    spec = json.loads(json.dumps(task["result"]["spec"]))
    spec["scenarios"] = []
    spec["status"] = "ready"
    spec["completeness"] = 100
    spec["checks"] = [{"key": "fake", "label": "伪造", "passed": True, "weight": 100}]
    updated = assistant.save_version(task["id"], json.dumps(spec, ensure_ascii=False))
    saved = service.store.get_spec(requirement.id, updated["result"]["saved_spec"]["version"])
    assert saved is not None
    assert saved.spec["status"] == "draft"
    assert saved.spec["completeness"] < 100
    assert any(item["key"] == "scenarios" and not item["passed"] for item in saved.spec["checks"])


def test_save_is_idempotent_and_input_change_blocks_save(tmp_path, store, service):
    requirement = _requirement_for_model(service)
    draft = _model_draft(requirement, requirement.questions)
    assistant = _direct_assistant(store, tmp_path / "secret.key", ScriptedModel([json.dumps(draft), json.dumps(draft)]))
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    first = assistant.save_version(task["id"], json.dumps(task["result"]["spec"], ensure_ascii=False))
    second = assistant.save_version(task["id"], json.dumps(task["result"]["spec"], ensure_ascii=False))
    assert first["result"]["saved_spec"]["version"] == second["result"]["saved_spec"]["version"]
    assert len(service.specs(requirement.id)) == 1

    second_task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    service.answer(requirement.id, "q4", "金额超过订单金额返回 422；无权限返回 403。")
    with pytest.raises(Conflict):
        assistant.save_version(second_task["id"], json.dumps(second_task["result"]["spec"], ensure_ascii=False))


def test_two_confirmers_only_run_once(tmp_path, store):
    requirement = _requirement_for_model(SpecService(store))
    draft = _model_draft(requirement, requirement.questions)
    entered = threading.Event()
    release = threading.Event()

    class BlockingModel:
        def __init__(self):
            self.calls = 0
            self.lock = threading.Lock()

        def complete(self, base_url, api_key, model, messages):
            with self.lock:
                self.calls += 1
            entered.set()
            release.wait(3)
            return json.dumps(draft)

    model = BlockingModel()
    other_store = Store(tmp_path / "spec_loom.db")
    other_store.init()
    first_assistant = _direct_assistant(store, tmp_path / "secret.key", model)
    second_assistant = _direct_assistant(other_store, tmp_path / "secret.key", model)
    _configure_store_ai(store, tmp_path / "secret.key")
    task_id = first_assistant.preview(requirement.id, "核对", True)["id"]
    barrier = threading.Barrier(2)
    errors = []

    def confirm(assistant):
        barrier.wait()
        try:
            assistant.confirm(task_id)
        except (Conflict, ValidationError) as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=confirm, args=(first_assistant,)),
        threading.Thread(target=confirm, args=(second_assistant,)),
    ]
    for thread in threads:
        thread.start()
    assert entered.wait(2)
    release.set()
    for thread in threads:
        thread.join(5)
    assert model.calls == 1
    assert len(errors) == 1
    assert store.get_task(task_id)["status"] == "succeeded"


def test_cancel_wins_over_late_model_result(tmp_path, store):
    requirement = _requirement_for_model(SpecService(store))
    draft = _model_draft(requirement, requirement.questions)
    entered = threading.Event()
    release = threading.Event()

    class BlockingModel:
        def complete(self, base_url, api_key, model, messages):
            entered.set()
            release.wait(3)
            return json.dumps(draft)

    assistant = _direct_assistant(store, tmp_path / "secret.key", BlockingModel())
    _configure_store_ai(store, tmp_path / "secret.key")
    task_id = assistant.preview(requirement.id, "核对", True)["id"]

    def run():
        assistant.confirm(task_id)

    thread = threading.Thread(target=run)
    thread.start()
    assert entered.wait(2)
    assistant.cancel(task_id)
    release.set()
    thread.join(5)
    assert store.get_task(task_id)["status"] == "cancelled"


def test_config_change_after_first_call_stops_next_request(tmp_path, store):
    requirement = _requirement_for_model(SpecService(store))
    calls = 0

    class ConfigDeletingModel:
        def complete(self, base_url, api_key, model, messages):
            nonlocal calls
            calls += 1
            store.delete_ai_config()
            return json.dumps(
                {
                    "judgment": {"findings": []},
                    "explanation": [],
                    "tool_request": {"name": "read_answers", "arguments": {}},
                }
            )

    assistant = _direct_assistant(store, tmp_path / "secret.key", ConfigDeletingModel())
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    assert calls == 1
    assert task["status"] == "partial"
    assert "配置" in task["error"]
    assert all(not step["sent"] for step in task["trace"])


def test_same_last4_key_replacement_changes_fingerprint(tmp_path, store):
    requirement = _requirement_for_model(SpecService(store))
    assistant = _direct_assistant(store, tmp_path / "secret.key", ScriptedModel([json.dumps(_model_draft(requirement, requirement.questions))]))
    _configure_store_ai(store, tmp_path / "secret.key", key="sk-first-1234")
    task = assistant.preview(requirement.id, "核对", True)
    _configure_store_ai(store, tmp_path / "secret.key", key="sk-other-1234")
    with pytest.raises(Conflict):
        assistant.confirm(task["id"])


def test_stale_execution_cannot_write_terminal(store):
    requirement = store.create_requirement(
        "stale",
        "客服创建退款申请，填写订单号和金额。",
        "客服",
        "",
        [],
    )
    task_id = "ait_stale"
    store.create_task(
        {
            "id": task_id,
            "requirement_id": requirement.id,
            "status": "awaiting_confirmation",
            "mode": "model",
            "config_version": 1,
            "config_fingerprint": "",
            "input_fingerprint": "sha256:x",
            "requirement_revision": 1,
            "scope_json": "{}",
            "result_json": None,
            "trace_json": "[]",
            "calls_used": 0,
            "budget_calls": 3,
            "cancel_requested": 0,
            "execution_token": "",
            "lease_expires_at": "",
            "saved_spec_id": "",
            "saved_spec_version": 0,
            "error": "",
            "created_at": "2026-12-05T00:00:00+00:00",
            "updated_at": "2026-12-05T00:00:00+00:00",
        }
    )
    assert store.claim_task(
        task_id,
        "token-a",
        "2026-12-05T00:00:00+00:00",
        "2026-12-05T00:00:01+00:00",
        requirement_revision=1,
        input_fingerprint="sha256:x",
    )
    assert not store.finish_task(
        task_id,
        "token-b",
        "succeeded",
        result_json=None,
        trace_json="[]",
        error="",
        now="2026-12-05T00:00:02+00:00",
    )
    assert store.recover_stale_tasks("2026-12-05T00:00:03+00:00") == 1
    assert store.get_task(task_id)["status"] == "partial"


def _awaiting_task(store, task_id):
    requirement = store.create_requirement(
        "lease",
        "客服创建退款申请，填写订单号和金额。",
        "客服",
        "",
        [],
    )
    store.create_task(
        {
            "id": task_id,
            "requirement_id": requirement.id,
            "status": "awaiting_confirmation",
            "mode": "model",
            "config_version": 1,
            "config_fingerprint": "",
            "input_fingerprint": "sha256:x",
            "requirement_revision": 1,
            "scope_json": "{}",
            "result_json": None,
            "trace_json": "[]",
            "calls_used": 0,
            "budget_calls": 3,
            "cancel_requested": 0,
            "execution_token": "",
            "lease_expires_at": "",
            "saved_spec_id": "",
            "saved_spec_version": 0,
            "error": "",
            "created_at": "2026-12-05T00:00:00+00:00",
            "updated_at": "2026-12-05T00:00:00+00:00",
        }
    )
    return task_id


def test_expired_lease_blocks_correct_token_trace_and_finish(store):
    task_id = _awaiting_task(store, "ait_lease_boundary")
    assert store.claim_task(
        task_id,
        "token-a",
        "2099-01-01T00:00:00+00:00",
        "2099-01-01T00:00:01+00:00",
        requirement_revision=1,
        input_fingerprint="sha256:x",
    )
    assert not store.update_running_task(
        task_id,
        "token-a",
        "2099-01-01T00:00:01+00:00",
        trace_json="[]",
        lease_expires_at="2099-01-01T00:00:02+00:00",
    )
    assert not store.finish_task(
        task_id,
        "token-a",
        "succeeded",
        result_json=None,
        trace_json="[]",
        error="",
        now="2099-01-01T00:00:01+00:00",
    )
    assert not store.finish_task(
        task_id,
        "token-a",
        "succeeded",
        result_json=None,
        trace_json="[]",
        error="",
        now="2099-01-01T00:00:02+00:00",
    )


def test_live_executor_can_extend_then_finish(store):
    task_id = _awaiting_task(store, "ait_lease_live")
    assert store.claim_task(
        task_id,
        "token-a",
        "2099-01-01T00:00:00+00:00",
        "2099-01-01T00:00:01+00:00",
        requirement_revision=1,
        input_fingerprint="sha256:x",
    )
    assert store.update_running_task(
        task_id,
        "token-a",
        "2099-01-01T00:00:00+00:00",
        trace_json="[]",
        lease_expires_at="2099-01-01T00:00:10+00:00",
    )
    assert store.finish_task(
        task_id,
        "token-a",
        "succeeded",
        result_json=None,
        trace_json="[]",
        error="",
        now="2099-01-01T00:00:09+00:00",
    )


def test_regular_query_recovers_expired_running_task(store):
    task_id = _awaiting_task(store, "ait_lease_query")
    assert store.claim_task(
        task_id,
        "token-a",
        "2020-01-01T00:00:00+00:00",
        "2020-01-01T00:00:01+00:00",
        requirement_revision=1,
        input_fingerprint="sha256:x",
    )
    loaded = store.get_task(task_id)
    assert loaded["status"] == "partial"
    assert "中断" in loaded["error"]


def test_config_generation_survives_delete(tmp_path, store):
    box = SecretBox(tmp_path / "secret.key")
    store.save_ai_config(
        base_url="http://127.0.0.1:9/v1",
        model="one",
        key_ciphertext=box.encrypt("sk-same-1234"),
        key_last4="1234",
        now="2026-12-05T00:00:00+08:00",
    )
    first = store.get_ai_config(with_secret=True)["version"]
    store.delete_ai_config()
    store.save_ai_config(
        base_url="http://127.0.0.1:9/v1",
        model="one",
        key_ciphertext=box.encrypt("sk-same-1234"),
        key_last4="1234",
        now="2026-12-05T00:00:01+08:00",
    )
    second = store.get_ai_config(with_secret=True)["version"]
    assert second > first


def test_redirect_is_refused_and_target_gets_no_authorization():
    target_hits = []

    class TargetHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            target_hits.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            return

    target = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
    target_thread = threading.Thread(target=target.serve_forever, daemon=True)
    target_thread.start()

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/capture")
            self.end_headers()

        def log_message(self, *_args):
            return

    redirect = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    redirect_thread = threading.Thread(target=redirect.serve_forever, daemon=True)
    redirect_thread.start()
    try:
        with pytest.raises(ModelFailure) as failure:
            OpenAICompatibleClient(timeout=1).complete(
                f"http://127.0.0.1:{redirect.server_port}/v1",
                "sk-secret",
                "test",
                [],
            )
        assert failure.value.category == "redirect"
        assert target_hits == []
    finally:
        redirect.shutdown()
        redirect.server_close()
        target.shutdown()
        target.server_close()


def test_invalid_model_source_refs_block_ready(tmp_path, store, service):
    requirement = _requirement_for_model(service)
    draft = _model_draft(requirement, requirement.questions, sources=[{"section": "entities", "label": "伪造", "refs": ["requirement:999"]}])
    assistant = _direct_assistant(store, tmp_path / "secret.key", ScriptedModel([json.dumps(draft)]))
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    assert task["status"] == "partial"
    assert task["result"]["spec"]["status"] == "draft"
    assert any("来源不存在" in item or "越界" in item for item in task["result"]["problems"])


def _drop_interface_refs(draft):
    draft["draft"]["interfaces"][0].pop("refs")


def _empty_interface_refs(draft):
    draft["draft"]["interfaces"][0]["refs"] = []


def _drop_field_sources(draft):
    draft["draft"]["entities"][0].pop("field_sources")


def _drop_one_field_source(draft):
    first = next(iter(draft["draft"]["entities"][0]["field_sources"]))
    draft["draft"]["entities"][0]["field_sources"].pop(first)


def _empty_one_field_source(draft):
    first = next(iter(draft["draft"]["entities"][0]["field_sources"]))
    draft["draft"]["entities"][0]["field_sources"][first] = []


def _drop_judgment(draft):
    draft.pop("judgment")


def _empty_explanation(draft):
    draft["explanation"] = []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (_drop_interface_refs, "接口 #1 缺少来源引用"),
        (_empty_interface_refs, "接口 #1 缺少来源引用"),
        (_drop_field_sources, "缺少字段来源映射"),
        (_drop_one_field_source, "缺少来源引用"),
        (_empty_one_field_source, "缺少来源引用"),
        (_drop_judgment, "缺少可展示的判断"),
        (_empty_explanation, "缺少可展示的解释"),
    ],
)
def test_missing_source_nodes_cannot_be_ready(tmp_path, store, service, mutate, expected):
    requirement = _requirement_for_model(service)
    payload = _model_draft(requirement, requirement.questions)
    mutate(payload)
    assistant = _direct_assistant(store, tmp_path / "secret.key", ScriptedModel([json.dumps(payload)]))
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    assert task["status"] == "partial"
    assert task["result"]["spec"]["status"] == "draft"
    assert any(expected in item for item in task["result"]["problems"])


def test_save_missing_field_sources_downgrades_to_draft(tmp_path, store, service):
    requirement = _requirement_for_model(service)
    draft = _model_draft(requirement, requirement.questions)
    assistant = _direct_assistant(
        store,
        tmp_path / "secret.key",
        ScriptedModel([json.dumps(draft)]),
    )
    _configure_store_ai(store, tmp_path / "secret.key")
    task = assistant.confirm(assistant.preview(requirement.id, "核对", True)["id"])
    assert task["status"] == "succeeded"

    edited = json.loads(json.dumps(task["result"]["spec"], ensure_ascii=False))
    edited["entities"][0].pop("field_sources")
    saved = assistant.save_version(task["id"], json.dumps(edited, ensure_ascii=False))
    assert saved["result"]["saved_spec"]["status"] == "draft"
    stored = store.get_spec(requirement.id, saved["result"]["saved_spec"]["version"])
    assert stored.spec["status"] == "draft"
    assert any("缺少字段来源映射" in item for item in stored.spec["validation_problems"])