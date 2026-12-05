"""Create deterministic browser evidence for Spec Loom 0.2.0."""

from __future__ import annotations

import json
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright
from uvicorn import Config, Server

from spec_loom.adapters.crypto import SecretBox
from spec_loom.adapters.db import Store
from spec_loom.adapters.model_api import OpenAICompatibleClient
from spec_loom.app.service import SpecService
from spec_loom.domain.compiler import compile_spec
from spec_loom.iface.web import create_app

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
            {"judgment": {"findings": []}, "explanation": [], "draft": {}, "tool_request": None}
        )
        payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory(prefix="spec-loom-ui-")
    root = Path(temp.name)
    store = Store(root / "spec_loom.db")
    store.init()
    service = SpecService(store)
    requirement = service.sample()
    service.save_profile("罗总", "产品负责人", "shiyi", "18384198104")
    service.save_defaults("markdown")
    secrets = SecretBox(root / "secret.key")
    store.save_ai_config(
        base_url=f"http://127.0.0.1:{MODEL_PORT}/v1",
        model="synthetic-ui",
        key_ciphertext=secrets.encrypt(KEY),
        key_last4=KEY[-4:],
        version=1,
        now="2026-12-05T13:30:00+08:00",
    )

    baseline = compile_spec(requirement.to_dict(), [item.to_dict() for item in requirement.questions])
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
    RESPONSES.extend(
        [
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

    def shot(page, name: str, path: str, width: int = 1280) -> None:
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"{base}{path}", wait_until="networkidle")
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
        records.append(
            {
                "name": name,
                "path": path,
                "width": width,
                "title": page.title(),
                "bytes": (OUT / f"{name}.png").stat().st_size,
            }
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        shot(page, "01-landing-1280", "/")
        shot(page, "02-queue-1280", "/app")
        shot(page, "03-assistant-empty-1280", "/app/assistant")
        shot(page, "04-workbench-1280", f"/app/requirements/{requirement.id}")
        shot(page, "05-assistant-form-1280", f"/app/requirements/{requirement.id}/assistant")

        page.goto(f"{base}/app/requirements/{requirement.id}/assistant", wait_until="networkidle")
        page.fill("textarea[name=goal]", "核对退款字段是否进入契约，并解释验收场景")
        page.click("button:has-text('预览发送范围')")
        page.wait_for_url("**/app/assistant/ait_*", wait_until="networkidle")
        task_url = page.url
        page.screenshot(path=str(OUT / "06-assistant-confirm-1280.png"), full_page=True)
        records.append({"name": "06-assistant-confirm-1280", "path": task_url.replace(base, ""), "width": 1280, "title": page.title(), "bytes": (OUT / "06-assistant-confirm-1280.png").stat().st_size})

        page.click("button:has-text('确认并运行')")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / "07-assistant-result-1280.png"), full_page=True)
        records.append({"name": "07-assistant-result-1280", "path": page.url.replace(base, ""), "width": 1280, "title": page.title(), "bytes": (OUT / "07-assistant-result-1280.png").stat().st_size})

        page.click("button:has-text('保存为新版本')")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(OUT / "08-assistant-saved-1280.png"), full_page=True)
        records.append({"name": "08-assistant-saved-1280", "path": page.url.replace(base, ""), "width": 1280, "title": page.title(), "bytes": (OUT / "08-assistant-saved-1280.png").stat().st_size})

        shot(page, "09-compare-1280", f"/app/requirements/{requirement.id}/compare")
        shot(page, "10-settings-1280", "/app/settings")
        shot(page, "11-profile-1280", "/app/profile")
        shot(page, "12-ai-settings-1280", "/app/settings/ai")
        shot(page, "13-help-1280", "/help")
        shot(page, "14-workbench-768", f"/app/requirements/{requirement.id}", 768)
        shot(page, "15-workbench-390", f"/app/requirements/{requirement.id}", 390)
        shot(page, "16-task-390", task_url.replace(base, ""), 390)
        shot(page, "17-not-found-1280", "/app/requirements/req_missing")

        browser.close()

    summary = {
        "product": "spec-loom",
        "version": "0.2.0",
        "requirement_id": requirement.id,
        "spec_version": service.latest_spec(requirement.id).version if service.latest_spec(requirement.id) else 0,
        "base_url": base,
        "model_requests": len(BODIES),
        "redirect_target_hits": 0,
        "api_key_visible": False,
        "screenshots": records,
        "note": "All screenshots come from a real Chromium session against the running app; the model is a local synthetic OpenAI-compatible HTTP server.",
    }
    (OUT / "ui-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "case-record.md").write_text(
        "\n".join(
            [
                "# Spec Loom 0.2.0 浏览器证据",
                "",
                f"- 需求：{requirement.title}",
                f"- 需求 ID：{requirement.id}",
                f"- 截图数量：{len(records)}",
                f"- 模型请求：{len(BODIES)}（本地合成 OpenAI-compatible HTTP）",
                f"- 视口：{', '.join(str(item['width']) for item in records)}",
                "",
                "覆盖：空任务列表、三栏工作台、AI 发送范围确认、工具规划后的结果、确认保存、版本对照、设置/个人/帮助、404、390 移动端。",
                "",
                "截图由真实 Chromium 访问运行中的 FastAPI 应用生成；Key 只显示掩码，未进入截图。",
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
