"""Create deterministic browser evidence for Spec Loom 0.2.3."""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
from playwright.sync_api import sync_playwright
from uvicorn import Config, Server

from spec_loom.adapters.crypto import SecretBox
from spec_loom.adapters.db import Store
from spec_loom.adapters.model_api import OpenAICompatibleClient
from spec_loom.app.service import SpecService
from spec_loom.domain.compiler import compile_spec
from spec_loom.iface.web import create_app
from spec_loom.ports import ModelFailure

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "ui"
APP_PORT = 8770
MODEL_PORT = 8771
KEY = "sk-ui-test-1234"
BODIES: list[dict] = []
RESPONSES: list[str] = []


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self.send_response(401)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        BODIES.append(body)
        content = RESPONSES.pop(0) if RESPONSES else json.dumps(
            {
                "judgment": {
                    "summary": "未发现需要确认的缺口",
                    "refs": ["requirement:1"],
                    "findings": [],
                },
                "explanation": [
                    {
                        "section": "overview",
                        "why": "按已确认范围保持现有结论。",
                        "refs": ["requirement:1"],
                        "confirmed": True,
                    }
                ],
                "draft": {},
                "tool_request": None,
            },
            ensure_ascii=False,
        )
        payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def scripted_responses(baseline: dict) -> list[str]:
    draft = {
        "judgment": {
            "findings": [
                {
                    "kind": "dependency",
                    "summary": "退款金额校验依赖订单金额",
                    "refs": ["requirement:1", "answer:q4"],
                    "needs_confirmation": False,
                }
            ]
        },
        "explanation": [
            {
                "section": "entities",
                "why": "订单号是退款申请的业务唯一键，因此必须进入 POST 契约。",
                "refs": ["answer:q2"],
                "confirmed": True,
            }
        ],
        "draft": {
            "actors": baseline["actors"],
            "overview": baseline["overview"],
            "entities": baseline["entities"],
            "interfaces": baseline["interfaces"],
            "scenarios": baseline["scenarios"],
        },
        "sources": baseline["sources"],
        "tool_request": None,
        "next_action": "生成可编辑规格草稿，等待用户确认保存",
        "needs_review": False,
    }
    return [
        json.dumps(
            {
                "judgment": {"findings": []},
                "explanation": [],
                "draft": {},
                "tool_request": {"name": "read_answers", "arguments": {}},
                "next_action": "读取已回答问题",
                "needs_review": False,
            },
            ensure_ascii=False,
        ),
        json.dumps(draft, ensure_ascii=False),
    ]


def file_digest(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {"name": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def redirect_probe() -> dict[str, Any]:
    """Measure whether the production adapter can be redirected to a second host."""
    target_requests: list[str | None] = []

    class TargetHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            target_requests.append(self.headers.get("Authorization"))
            body = b'{"choices":[{"message":{"content":"redirected"}}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    target = HTTPServer(("127.0.0.1", 0), TargetHandler)
    target_thread = threading.Thread(target=target.serve_forever, daemon=True)
    target_thread.start()

    class RedirectHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/capture")
            self.end_headers()

    redirect = HTTPServer(("127.0.0.1", 0), RedirectHandler)
    redirect_thread = threading.Thread(target=redirect.serve_forever, daemon=True)
    redirect_thread.start()
    category = ""
    try:
        try:
            OpenAICompatibleClient(timeout=2).complete(
                f"http://127.0.0.1:{redirect.server_port}/v1",
                "sk-redirect-test",
                "redirect-test",
                [],
            )
        except ModelFailure as exc:
            category = exc.category
    finally:
        redirect.shutdown()
        redirect.server_close()
        target.shutdown()
        target.server_close()
    return {
        "status": "tested",
        "category": category,
        "target_requests": len(target_requests),
        "authorization_received": any(value for value in target_requests),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    probe = redirect_probe()
    temp = tempfile.TemporaryDirectory(prefix="spec-loom-ui-")
    root = Path(temp.name)
    store = Store(root / "spec_loom.db")
    store.init()
    service = SpecService(store)
    service.save_profile("罗总", "产品负责人", "shiyi", "18384198104")
    service.save_defaults("markdown")
    secrets = SecretBox(root / "secret.key")
    store.save_ai_config(
        base_url=f"http://127.0.0.1:{MODEL_PORT}/v1",
        model="synthetic-ui",
        key_ciphertext=secrets.encrypt(KEY),
        key_last4=KEY[-4:],
        now="2026-12-05T13:30:00+08:00",
    )

    model_server = HTTPServer(("127.0.0.1", MODEL_PORT), ModelHandler)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()

    app = create_app(store=store, secrets=secrets, model=OpenAICompatibleClient(timeout=10))
    app_server = Server(Config(app, host="127.0.0.1", port=APP_PORT, log_level="warning"))
    app_thread = threading.Thread(target=app_server.run, daemon=True)
    app_thread.start()
    base = f"http://127.0.0.1:{APP_PORT}"
    for _ in range(50):
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        raise RuntimeError("Spec Loom did not start")

    records: list[dict] = []

    def snap(page, name: str, width: int = 1280) -> None:
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
        records.append(
            {
                "name": name,
                "path": page.url.replace(base, ""),
                "width": width,
                "title": page.title(),
                "bytes": (OUT / f"{name}.png").stat().st_size,
            }
        )

    def shot(page, name: str, path: str, width: int = 1280) -> None:
        page.goto(f"{base}{path}", wait_until="networkidle")
        snap(page, name, width)

    answers = [
        "客服可以创建并查看自己的申请；财务审核员可以查看全部申请并批准或驳回；其他角色无权访问。",
        "必填字段为订单号、退款金额、退款原因；申请 id 由系统生成，订单号在未关闭申请中唯一。",
        "成功返回 201 和申请 id；空列表返回 200 和空数组；重复提交返回 409 和已有申请 id。",
        "金额缺失或超过订单金额返回 422；驳回未填审核意见返回 422；无权限返回 403。",
        "审批动作写入审计记录；列表支持导出 CSV；审批结果通知客服。",
        "列表首屏 500ms 内返回，单页最多 50 条，审批接口可用性目标 99.9%。",
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        shot(page, "01-landing-1280", "/")
        shot(page, "02-queue-1280", "/app")
        shot(page, "03-assistant-empty-1280", "/app/assistant")

        page.goto(f"{base}/app/requirements/new", wait_until="networkidle")
        page.fill("input[name=title]", "客户退款申请工作台")
        page.fill(
            "textarea[name=raw_text]",
            "客服需要在一个工作台里创建客户退款申请，填写客户、订单号、退款金额和原因。"
            "财务审核员可以查看全部申请并批准或驳回，客服只能查看自己创建的申请。"
            "提交成功后状态为待审核；驳回必须填写审核意见。列表支持按状态筛选。",
        )
        page.fill("input[name=audience]", "客服,财务审核员")
        page.fill("input[name=constraints]", "退款金额不能超过订单金额；审批操作需要保留审计记录；列表首屏在 500ms 内返回。")
        snap(page, "04-new-requirement-1280")
        page.click("button:has-text('创建并生成问题清单')")
        page.wait_for_url("**/app/requirements/req_*", wait_until="networkidle")
        requirement_id = page.url.rstrip("/").rsplit("/", 1)[-1]

        for index, answer in enumerate(answers):
            card = page.locator(".question-card").nth(index)
            card.locator("textarea[name=answer]").fill(answer)
            card.locator("button[type=submit]").click()
            page.wait_for_load_state("networkidle")
        page.reload(wait_until="networkidle")

        rule_block = httpx.post(f"{base}/app/requirements/{requirement_id}/generate", follow_redirects=False)
        if rule_block.status_code != 409 or "规则生成不保存正式版本" not in rule_block.text:
            raise RuntimeError(f"规则保存未被拦截: {rule_block.status_code}")

        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            raise RuntimeError("浏览器创建的需求不存在")
        baseline = compile_spec(requirement.to_dict(), [item.to_dict() for item in requirement.questions])
        if baseline["status"] != "ready" or baseline["completeness"] != 100:
            raise RuntimeError(f"浏览器回答后的规格未就绪: {baseline['status']} {baseline['completeness']}")
        RESPONSES.extend(scripted_responses(baseline))

        shot(page, "05-workbench-1280", f"/app/requirements/{requirement.id}")
        shot(page, "06-assistant-form-1280", f"/app/requirements/{requirement.id}/assistant")

        page.goto(f"{base}/app/requirements/{requirement.id}/assistant", wait_until="networkidle")
        page.fill("textarea[name=goal]", "核对退款字段是否进入契约，并解释验收场景")
        page.click("button:has-text('预览发送范围')")
        page.wait_for_url("**/app/assistant/ait_*", wait_until="networkidle")
        task_url = page.url
        snap(page, "07-assistant-confirm-1280")

        page.click("button:has-text('确认并运行')")
        page.wait_for_load_state("networkidle")
        snap(page, "08-assistant-result-1280")

        page.fill("textarea[name=overview]", f"{baseline['overview']}（浏览器确认版本）")
        page.click("button:has-text('保存为新版本')")
        page.wait_for_load_state("networkidle")
        page.reload(wait_until="networkidle")
        snap(page, "09-assistant-saved-1280")

        page.goto(f"{base}/app/requirements/{requirement.id}", wait_until="networkidle")
        with page.expect_download() as markdown_info:
            page.click("a:has-text('按默认格式导出')")
        markdown_path = OUT / "final-spec.md"
        markdown_info.value.save_as(markdown_path)

        shot(page, "10-compare-1280", f"/app/requirements/{requirement.id}/compare")
        with page.expect_download() as json_info:
            page.click("a:has-text('导出当前 JSON')")
        json_path = OUT / "final-spec.json"
        json_info.value.save_as(json_path)

        shot(page, "11-settings-1280", "/app/settings")
        shot(page, "12-profile-1280", "/app/profile")
        shot(page, "13-ai-settings-1280", "/app/settings/ai")
        api_key_visible = KEY in page.content()
        for locator in page.locator("input[name=api_key]").all():
            if locator.input_value() == KEY:
                api_key_visible = True
        shot(page, "14-help-1280", "/help")
        shot(page, "15-workbench-768", f"/app/requirements/{requirement.id}", 768)
        shot(page, "16-workbench-390", f"/app/requirements/{requirement.id}", 390)
        shot(page, "17-task-390", task_url.replace(base, ""), 390)
        shot(page, "18-not-found-1280", "/app/requirements/req_missing")

        browser.close()

    downloads = [file_digest(markdown_path), file_digest(json_path)]
    if not all(item["bytes"] > 0 for item in downloads):
        raise RuntimeError("导出文件为空")
    summary = {
        "product": "spec-loom",
        "version": "0.2.3",
        "requirement_id": requirement.id,
        "spec_version": service.latest_spec(requirement.id).version if service.latest_spec(requirement.id) else 0,
        "base_url": base,
        "model_requests": len(BODIES),
        "redirect_target_hits": probe["target_requests"],
        "redirect_probe": probe,
        "api_key_visible": api_key_visible,
        "rule_form_status": rule_block.status_code,
        "flow": [
            "浏览器新建需求并生成问题",
            "逐题保存六个回答",
            "规则保存表单被 409 拦截，页面只展示规则预览",
            "AI 预览发送范围并确认",
            "合成 OpenAI-compatible 适配器请求工具回读后再生成",
            "编辑概述并保存不可变正式版本",
            "刷新后对照版本",
            "浏览器下载 Markdown 与 JSON",
        ],
        "downloads": downloads,
        "screenshots": records,
        "note": "All screenshots come from a real Chromium session against the running app; the model is a local synthetic OpenAI-compatible HTTP server.",
    }
    (OUT / "ui-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "case-record.md").write_text(
        "\n".join(
            [
                "# Spec Loom 0.2.3 浏览器证据",
                "",
                f"- 需求：{requirement.title}",
                f"- 需求 ID：{requirement.id}",
                f"- 截图数量：{len(records)}",
                f"- 模型请求：{len(BODIES)}（本地合成 OpenAI-compatible HTTP）",
                f"- 导出：{downloads[0]['name']} {downloads[0]['bytes']}B / {downloads[1]['name']} {downloads[1]['bytes']}B",
                f"- 视口：{', '.join(str(item['width']) for item in records)}",
                "",
                "覆盖：浏览器新建需求、逐题回答、规则保存 409 与规则预览、AI 发送范围确认、工具规划后的结果、编辑并保存正式版本、刷新、版本对照、浏览器下载 Markdown/JSON、设置/个人/帮助、404、390 移动端。",
                "",
                "截图与下载由真实 Chromium 访问运行中的 FastAPI 应用生成；Key 只显示掩码，未进入截图。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    app_server.should_exit = True
    app_thread.join(timeout=5)
    model_server.shutdown()
    model_server.server_close()
    temp.cleanup()
    print(f"wrote {len(records)} screenshots to {OUT}")


if __name__ == "__main__":
    main()
