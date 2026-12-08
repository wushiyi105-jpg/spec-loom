"""FastAPI web interface and JSON API for Spec Loom."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from spec_loom import __version__
from spec_loom.adapters.crypto import SecretBox
from spec_loom.adapters.db import Store
from spec_loom.adapters.model_api import OpenAICompatibleClient
from spec_loom.app.assistant import AssistantService
from spec_loom.app.service import SpecService
from spec_loom.domain.compiler import compile_spec
from spec_loom.domain.models import now_iso
from spec_loom.ports import Conflict, ModelPort, ValidationError

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = PACKAGE_ROOT / "resources" / "templates"
STATIC_DIR = PACKAGE_ROOT / "resources" / "static"

STATUS_LABELS = {
    "awaiting_confirmation": "待确认",
    "running": "运行中",
    "succeeded": "已完成",
    "partial": "部分完成",
    "failed": "失败",
    "cancelled": "已取消",
    "saved": "已存版本",
}


class RequirementIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    raw_text: str = Field(min_length=10, max_length=8000)
    audience: str = Field(default="", max_length=200)
    constraints: str = Field(default="", max_length=4000)


class AnswerIn(BaseModel):
    question_id: str = Field(min_length=2, max_length=40)
    answer: str = Field(min_length=2, max_length=2000)


class AssistantPreviewIn(BaseModel):
    goal: str = Field(default="", max_length=500)
    include_version: bool = True


class SpecSaveIn(BaseModel):
    spec_json: str = Field(min_length=20, max_length=500_000)


def _valid_base_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def create_app(
    store: Store | None = None,
    data_dir: str | Path | None = None,
    *,
    secrets: SecretBox | None = None,
    model: ModelPort | None = None,
    assistant: AssistantService | None = None,
) -> FastAPI:
    root = Path(data_dir or os.environ.get("SPEC_LOOM_DATA_DIR", Path.home() / ".spec-loom"))
    if store is None:
        store = Store(root / "spec_loom.db")
        store.init()
    else:
        root = store.db_path.parent
    store.recover_stale_tasks(now_iso())
    service = SpecService(store)
    secrets = secrets or SecretBox(root / "secret.key")
    model = model or OpenAICompatibleClient(timeout=30)
    assistant = assistant or AssistantService(store, service, secrets, model)

    app = FastAPI(title="Spec Loom", version=__version__)
    app.state.store = store
    app.state.service = service
    app.state.assistant = assistant
    app.state.secrets = secrets
    app.state.model = model
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    def context(request: Request, **extra: Any) -> dict[str, Any]:
        return {
            "request": request,
            "version": __version__,
            "status_labels": STATUS_LABELS,
            **extra,
        }

    def html_error(request: Request, title: str, message: str, status_code: int, back: str = "/app"):
        return templates.TemplateResponse(
            request,
            "error.html",
            context(request, title=title, message=message, back=back),
            status_code=status_code,
        )

    def render_task(request: Request, task_id: str, *, error: str | None = None, notice: str | None = None):
        task = store.get_task(task_id)
        if task is None:
            return html_error(request, "任务不存在", "这个助手任务可能已被删除。", 404, "/app/assistant")
        result = task.get("result") or {}
        spec = result.get("spec") or {}
        spec_pretty = json.dumps(spec, ensure_ascii=False, indent=2) if spec else ""
        spec_parts = {
            "overview": spec.get("overview", ""),
            "entities": json.dumps(spec.get("entities", []), ensure_ascii=False, indent=2),
            "interfaces": json.dumps(spec.get("interfaces", []), ensure_ascii=False, indent=2),
            "scenarios": json.dumps(spec.get("scenarios", []), ensure_ascii=False, indent=2),
        }
        if task["status"] == "saved" and result.get("saved_spec"):
            notice = notice or f"已保存为 v{result['saved_spec']['version']}，旧版本未改变。"
        return templates.TemplateResponse(
            request,
            "assistant_task.html",
            context(
                request,
                task=task,
                spec_pretty=spec_pretty,
                spec_parts=spec_parts,
                error=error,
                notice=notice,
            ),
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/", response_class=HTMLResponse)
    def landing(request: Request):
        requirements = service.list_requirements()
        return templates.TemplateResponse(
            request,
            "landing.html",
            context(request, count=len(requirements), requirements=requirements[:5]),
        )

    @app.get("/app", response_class=HTMLResponse)
    def dashboard(request: Request):
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            context(request, requirements=service.list_requirements()),
        )

    @app.get("/app/requirements/new", response_class=HTMLResponse)
    def new_requirement(request: Request):
        return templates.TemplateResponse(request, "new.html", context(request, error=None, form={}))

    @app.post("/app/requirements", response_class=HTMLResponse)
    def create_requirement(
        request: Request,
        title: str = Form(""),
        raw_text: str = Form(""),
        audience: str = Form(""),
        constraints: str = Form(""),
    ):
        try:
            requirement = service.create_requirement(title, raw_text, audience, constraints)
        except ValidationError as exc:
            return templates.TemplateResponse(
                request,
                "new.html",
                context(
                    request,
                    error=str(exc),
                    form={"title": title, "raw_text": raw_text, "audience": audience, "constraints": constraints},
                ),
                status_code=400,
            )
        return RedirectResponse(f"/app/requirements/{requirement.id}", status_code=303)

    @app.get("/app/requirements/{requirement_id}", response_class=HTMLResponse)
    def workbench(request: Request, requirement_id: str):
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
        latest = service.latest_spec(requirement_id)
        spec = latest.spec if latest else compile_spec(requirement.to_dict(), [q.to_dict() for q in requirement.questions])
        return templates.TemplateResponse(
            request,
            "workbench.html",
            context(
                request,
                requirement=requirement,
                spec=spec,
                latest=latest,
                versions=service.specs(requirement_id),
                tasks=store.list_tasks(requirement_id, limit=4),
                answered=sum(1 for q in requirement.questions if q.status == "answered"),
                total=len(requirement.questions),
            ),
        )

    @app.post("/app/requirements/{requirement_id}/questions/{question_id}")
    def answer_question(requirement_id: str, question_id: str, answer: str = Form("")):
        try:
            service.answer(requirement_id, question_id, answer)
        except KeyError:
            raise HTTPException(status_code=404, detail="问题或需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse(f"/app/requirements/{requirement_id}#questions", status_code=303)

    @app.post("/app/requirements/{requirement_id}/generate")
    def generate_spec(request: Request, requirement_id: str):
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
        return html_error(
            request,
            "规则生成不保存正式版本",
            "规则编译只提供带“规则离线”标记的预览。请到 AI 助手页，由模型生成并经你确认后保存为正式版本。",
            409,
            f"/app/requirements/{requirement_id}/assistant",
        )

    @app.get("/app/requirements/{requirement_id}/compare", response_class=HTMLResponse)
    def compare(request: Request, requirement_id: str):
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
        return templates.TemplateResponse(
            request,
            "compare.html",
            context(request, requirement=requirement, comparison=service.compare(requirement_id)),
        )

    @app.get("/app/requirements/{requirement_id}/assistant", response_class=HTMLResponse)
    def assistant_requirement(request: Request, requirement_id: str, error: str | None = None, notice: str | None = None):
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
        config = store.get_ai_config()
        return templates.TemplateResponse(
            request,
            "assistant_requirement.html",
            context(
                request,
                requirement=requirement,
                config=config,
                tasks=store.list_tasks(requirement_id, limit=8),
                goal="",
                error=error,
                notice=notice,
            ),
        )

    @app.post("/app/requirements/{requirement_id}/assistant")
    def assistant_preview(
        request: Request,
        requirement_id: str,
        goal: str = Form(""),
        include_version: str | None = Form(None),
    ):
        try:
            task = assistant.preview(requirement_id, goal, include_version is not None)
        except KeyError:
            return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
        except ValidationError as exc:
            requirement = service.get_requirement(requirement_id)
            if requirement is None:
                return html_error(request, "需求不存在", "这条需求可能已被删除。", 404)
            return templates.TemplateResponse(
                request,
                "assistant_requirement.html",
                context(
                    request,
                    requirement=requirement,
                    config=store.get_ai_config(),
                    tasks=store.list_tasks(requirement_id, limit=8),
                    goal=goal,
                    error=str(exc),
                    notice=None,
                ),
                status_code=400,
            )
        return RedirectResponse(f"/app/assistant/{task['id']}", status_code=303)

    @app.get("/app/assistant", response_class=HTMLResponse)
    def assistant_index(request: Request):
        return templates.TemplateResponse(
            request,
            "assistant_index.html",
            context(request, tasks=store.list_recent_tasks(30)),
        )

    @app.get("/app/assistant/{task_id}", response_class=HTMLResponse)
    def assistant_task_page(request: Request, task_id: str, saved: str | None = None):
        return render_task(request, task_id, notice="已保存为新版本。" if saved else None)

    @app.post("/app/assistant/{task_id}/confirm")
    def assistant_confirm(request: Request, task_id: str):
        try:
            assistant.confirm(task_id)
        except KeyError:
            return html_error(request, "任务不存在", "这个助手任务可能已被删除。", 404, "/app/assistant")
        except Conflict as exc:
            return render_task(request, task_id, error=str(exc))
        except ValidationError as exc:
            return render_task(request, task_id, error=str(exc))
        return RedirectResponse(f"/app/assistant/{task_id}", status_code=303)

    @app.post("/app/assistant/{task_id}/cancel")
    def assistant_cancel(request: Request, task_id: str):
        try:
            assistant.cancel(task_id)
        except KeyError:
            return html_error(request, "任务不存在", "这个助手任务可能已被删除。", 404, "/app/assistant")
        return RedirectResponse(f"/app/assistant/{task_id}", status_code=303)

    @app.post("/app/assistant/{task_id}/save")
    def assistant_save(
        request: Request,
        task_id: str,
        spec_json: str = Form(""),
        overview: str = Form(""),
        entities_json: str = Form(""),
        interfaces_json: str = Form(""),
        scenarios_json: str = Form(""),
    ):
        task = store.get_task(task_id)
        if task is None:
            return html_error(request, "任务不存在", "这个助手任务可能已被删除。", 404, "/app/assistant")
        try:
            if spec_json.strip():
                payload = spec_json
            else:
                base = dict(task.get("result", {}).get("spec", {}))
                if not base:
                    raise ValidationError("任务尚无可保存的规格")
                base["overview"] = overview.strip()
                base["entities"] = json.loads(entities_json)
                base["interfaces"] = json.loads(interfaces_json)
                base["scenarios"] = json.loads(scenarios_json)
                payload = json.dumps(base, ensure_ascii=False)
            assistant.save_version(task_id, payload)
        except KeyError:
            return html_error(request, "任务不存在", "这个助手任务可能已被删除。", 404, "/app/assistant")
        except (ValidationError, Conflict) as exc:
            return render_task(request, task_id, error=str(exc))
        except json.JSONDecodeError as exc:
            return render_task(request, task_id, error=f"规格 JSON 无法解析：{exc}")
        return RedirectResponse(f"/app/assistant/{task_id}?saved=1", status_code=303)

    @app.get("/app/profile", response_class=HTMLResponse)
    def profile_page(request: Request, saved: str | None = None, error: str | None = None):
        return templates.TemplateResponse(
            request,
            "profile.html",
            context(request, settings=service.settings(), notice="已保存个人资料。" if saved else None, error=error),
        )

    @app.post("/app/profile")
    def profile_save(
        display_name: str = Form(""),
        role: str = Form(""),
        author_name: str = Form(""),
        author_contact: str = Form(""),
    ):
        try:
            service.save_profile(display_name, role, author_name, author_contact)
        except ValidationError as exc:
            return RedirectResponse(f"/app/profile?error={quote(str(exc))}", status_code=303)
        return RedirectResponse("/app/profile?saved=1", status_code=303)

    @app.get("/app/settings", response_class=HTMLResponse)
    def settings_page(request: Request, saved: str | None = None, error: str | None = None):
        return templates.TemplateResponse(
            request,
            "settings.html",
            context(request, settings=service.settings(), notice="已保存设置。" if saved else None, error=error),
        )

    @app.post("/app/settings")
    def settings_save(export_format: str = Form("markdown")):
        try:
            service.save_defaults(export_format)
        except ValidationError as exc:
            return RedirectResponse(f"/app/settings?error={quote(str(exc))}", status_code=303)
        return RedirectResponse("/app/settings?saved=1", status_code=303)

    @app.get("/app/settings/ai", response_class=HTMLResponse)
    def ai_settings_page(request: Request, saved: str | None = None, notice: str | None = None, error: str | None = None):
        return templates.TemplateResponse(
            request,
            "ai_settings.html",
            context(
                request,
                config=store.get_ai_config(),
                notice=notice or ("配置已加密保存；未发起任何模型请求。" if saved else None),
                error=error,
            ),
        )

    @app.post("/app/settings/ai")
    def ai_settings_save(
        base_url: str = Form(""),
        model: str = Form(""),
        api_key: str = Form(""),
    ):
        existing = store.get_ai_config(with_secret=True)
        if not _valid_base_url(base_url):
            return RedirectResponse("/app/settings/ai?error=Base+URL+必须以+http(s)+开头并包含主机", status_code=303)
        if not model.strip():
            return RedirectResponse("/app/settings/ai?error=模型名不能为空", status_code=303)
        if not api_key.strip() and not existing:
            return RedirectResponse("/app/settings/ai?error=首次配置必须填写+API+Key", status_code=303)
        ciphertext = secrets.encrypt(api_key.strip()) if api_key.strip() else existing["key_ciphertext"]
        last4 = api_key.strip()[-4:] if api_key.strip() else existing["key_last4"]
        store.save_ai_config(
            base_url=base_url.strip(),
            model=model.strip(),
            key_ciphertext=ciphertext,
            key_last4=last4,
            now=now_iso(),
        )
        return RedirectResponse("/app/settings/ai?saved=1", status_code=303)

    @app.post("/app/settings/ai/test")
    def ai_settings_test():
        config = store.get_ai_config(with_secret=True)
        if not config:
            return RedirectResponse("/app/settings/ai?error=尚未保存模型配置", status_code=303)
        try:
            key = secrets.decrypt(config["key_ciphertext"])
            model.complete(
                config["base_url"],
                key,
                config["model"],
                [
                    {"role": "system", "content": "Return the single word pong."},
                    {"role": "user", "content": "ping"},
                ],
            )
        except Exception as exc:  # noqa: BLE001 - user-triggered connection test
            return RedirectResponse(f"/app/settings/ai?error={quote(type(exc).__name__ + ': ' + str(exc))}", status_code=303)
        return RedirectResponse("/app/settings/ai?notice=连接成功%3B+测试请求已发送", status_code=303)

    @app.post("/app/settings/ai/delete")
    def ai_settings_delete():
        store.delete_ai_config()
        return RedirectResponse("/app/settings/ai?saved=1", status_code=303)

    @app.get("/help", response_class=HTMLResponse)
    def help_page(request: Request):
        return templates.TemplateResponse(request, "help.html", context(request))

    @app.get("/app/requirements/{requirement_id}/export.md")
    def export_markdown(requirement_id: str):
        try:
            body = service.export_markdown(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return PlainTextResponse(
            body,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{requirement_id}.md"'},
        )

    @app.get("/app/requirements/{requirement_id}/export.json")
    def export_json_page(requirement_id: str):
        try:
            payload = service.export_json(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{requirement_id}.json"'})

    @app.get("/app/requirements/{requirement_id}/export")
    def export_default(requirement_id: str):
        if service.settings().get("export_format") == "json":
            return export_json_page(requirement_id)
        return export_markdown(requirement_id)

    # JSON API --------------------------------------------------------------
    @app.get("/api/requirements")
    def api_list() -> dict[str, Any]:
        return {"items": [item.to_dict() for item in service.list_requirements()]}

    @app.post("/api/requirements", status_code=201)
    def api_create(payload: RequirementIn) -> dict[str, Any]:
        try:
            requirement = service.create_requirement(
                payload.title, payload.raw_text, payload.audience, payload.constraints
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return requirement.to_dict()

    @app.get("/api/requirements/{requirement_id}")
    def api_get(requirement_id: str) -> dict[str, Any]:
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="需求不存在")
        return requirement.to_dict()

    @app.post("/api/requirements/{requirement_id}/answers")
    def api_answer(requirement_id: str, payload: AnswerIn) -> dict[str, Any]:
        try:
            requirement = service.answer(requirement_id, payload.question_id, payload.answer)
        except KeyError:
            raise HTTPException(status_code=404, detail="问题或需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return requirement.to_dict()

    @app.post("/api/requirements/{requirement_id}/spec", status_code=201)
    def api_generate(requirement_id: str) -> dict[str, Any]:
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="需求不存在")
        raise HTTPException(
            status_code=409,
            detail="规则编译只提供预览，不创建正式版本；请通过 AI 助手预览、确认模型任务并保存",
        )

    @app.get("/api/requirements/{requirement_id}/spec")
    def api_spec(requirement_id: str) -> dict[str, Any]:
        spec = service.latest_spec(requirement_id)
        if spec is None:
            raise HTTPException(status_code=404, detail="尚未生成规格")
        return spec.to_dict()

    @app.post("/api/requirements/{requirement_id}/assistant/preview", status_code=201)
    def api_assistant_preview(requirement_id: str, payload: AssistantPreviewIn) -> dict[str, Any]:
        try:
            return assistant.preview(requirement_id, payload.goal, payload.include_version)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/assistant/{task_id}")
    def api_assistant_task(task_id: str) -> dict[str, Any]:
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task

    @app.post("/api/assistant/{task_id}/confirm")
    def api_assistant_confirm(task_id: str) -> dict[str, Any]:
        try:
            return assistant.confirm(task_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在") from None
        except Conflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/assistant/{task_id}/save")
    def api_assistant_save(task_id: str, payload: SpecSaveIn) -> dict[str, Any]:
        try:
            return assistant.save_version(task_id, payload.spec_json)
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在") from None
        except Conflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except (ValidationError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/requirements/{requirement_id}/export.json")
    def api_export(requirement_id: str) -> dict[str, Any]:
        try:
            return service.export_json(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        except ValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    return app
