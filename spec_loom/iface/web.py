"""FastAPI web interface and JSON API for Spec Loom."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from spec_loom import __version__
from spec_loom.adapters.db import Store
from spec_loom.app.service import SpecService, ValidationError
from spec_loom.domain.compiler import compile_spec

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = PACKAGE_ROOT / "resources" / "templates"
STATIC_DIR = PACKAGE_ROOT / "resources" / "static"


class RequirementIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    raw_text: str = Field(min_length=10, max_length=8000)
    audience: str = Field(default="", max_length=200)
    constraints: str = Field(default="", max_length=4000)


class AnswerIn(BaseModel):
    question_id: str = Field(min_length=2, max_length=40)
    answer: str = Field(min_length=2, max_length=2000)


def create_app(store: Store | None = None, data_dir: str | Path | None = None) -> FastAPI:
    if store is None:
        root = Path(data_dir or os.environ.get("SPEC_LOOM_DATA_DIR", Path.home() / ".spec-loom"))
        store = Store(root / "spec_loom.db")
        store.init()
    service = SpecService(store)

    app = FastAPI(title="Spec Loom", version=__version__)
    app.state.store = store
    app.state.service = service
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    def context(request: Request, **extra: Any) -> dict[str, Any]:
        return {"request": request, "version": __version__, **extra}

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
            raise HTTPException(status_code=404, detail="需求不存在")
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
    def generate_spec(requirement_id: str):
        try:
            service.generate(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        return RedirectResponse(f"/app/requirements/{requirement_id}", status_code=303)

    @app.get("/app/requirements/{requirement_id}/compare", response_class=HTMLResponse)
    def compare(request: Request, requirement_id: str):
        requirement = service.get_requirement(requirement_id)
        if requirement is None:
            raise HTTPException(status_code=404, detail="需求不存在")
        return templates.TemplateResponse(
            request,
            "compare.html",
            context(request, requirement=requirement, comparison=service.compare(requirement_id)),
        )

    @app.get("/app/requirements/{requirement_id}/export.md")
    def export_markdown(requirement_id: str):
        try:
            body = service.export_markdown(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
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
        return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{requirement_id}.json"'})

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
        try:
            spec = service.generate(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None
        return spec.to_dict()

    @app.get("/api/requirements/{requirement_id}/spec")
    def api_spec(requirement_id: str) -> dict[str, Any]:
        spec = service.latest_spec(requirement_id)
        if spec is None:
            raise HTTPException(status_code=404, detail="尚未生成规格")
        return spec.to_dict()

    @app.get("/api/requirements/{requirement_id}/export.json")
    def api_export(requirement_id: str) -> dict[str, Any]:
        try:
            return service.export_json(requirement_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="需求不存在") from None

    return app
