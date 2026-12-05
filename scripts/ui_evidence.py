"""Create deterministic browser evidence for the Spec Loom workbench."""

from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright
from uvicorn import Config, Server

from spec_loom.adapters.db import Store
from spec_loom.app.service import SpecService
from spec_loom.iface.web import create_app

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "ui"
PORT = 8770


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory(prefix="spec-loom-ui-")
    store = Store(Path(temp.name) / "spec_loom.db")
    store.init()
    requirement = SpecService(store).sample()
    app = create_app(store=store)
    server = Server(Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{PORT}"
    for _ in range(50):
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        raise RuntimeError("Spec Loom did not start")

    pages = [
        ("01-landing-1280", "/", 1280),
        ("02-queue-1280", "/app", 1280),
        ("03-queue-768", "/app", 768),
        ("04-workbench-1280", f"/app/requirements/{requirement.id}", 1280),
        ("05-workbench-768", f"/app/requirements/{requirement.id}", 768),
        ("06-workbench-390", f"/app/requirements/{requirement.id}", 390),
        ("07-compare-1280", f"/app/requirements/{requirement.id}/compare", 1280),
        ("08-landing-390", "/", 390),
    ]
    records = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for name, path, width in pages:
            page = browser.new_page(viewport={"width": width, "height": 900}, device_scale_factor=1)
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
            page.close()
        browser.close()

    summary = {
        "product": "spec-loom",
        "version": "0.1.0",
        "requirement_id": requirement.id,
        "spec_version": requirement.spec_version,
        "base_url": base,
        "screenshots": records,
        "note": "All screenshots come from a real Chromium session against the running app.",
    }
    (OUT / "ui-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "case-record.md").write_text(
        "\n".join(
            [
                "# Spec Loom 浏览器证据",
                "",
                f"- 需求：{requirement.title}",
                f"- 需求 ID：{requirement.id}",
                f"- 规格版本：v{requirement.spec_version}",
                f"- 截图数量：{len(records)}",
                f"- 视口：{', '.join(str(item['width']) for item in records)}",
                "",
                "截图由真实 Chromium 访问运行中的 FastAPI 应用生成。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    server.should_exit = True
    thread.join(timeout=5)
    temp.cleanup()
    print(f"wrote {len(records)} screenshots to {OUT}")


if __name__ == "__main__":
    main()
