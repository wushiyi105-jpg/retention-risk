"""FastAPI entry point for retention_risk."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from retention_risk import __version__
from retention_risk.domain import ai_settings, spec
from retention_risk.domain.engine import (
    CaseValidationError,
    ConfirmedVersionError,
    EditsRejected,
    FactsError,
    GateFailure,
    PlanNotFound,
    TamperError,
    apply_edits,
    build_draft,
    confirm_plan,
    run_agent_plan,
    run_plan,
)
from retention_risk.domain.model import (
    ModelConfigError,
    ModelHTTPError,
    ModelOutputError,
    ModelTimeout,
)
from retention_risk.domain.plan import PlanError
from retention_risk.domain.store import PlanStore

app = FastAPI(title="离职预警", version=__version__)
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parents[1] / "static")),
    name="static",
)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "retention-risk-case.json"


def _store() -> PlanStore:
    return PlanStore()


def _row(review_id: str) -> dict[str, Any]:
    row = _store().get(review_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown review_id: {review_id}")
    return row


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="workbench.html",
        context={
            "title": "离职预警 · 总览",
            "version": __version__,
            "difference": spec.DIFFERENCE,
            "stats": _store().summary(),
        },
    )


@app.post("/intake")
def intake(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/reports")
def create_report(case: dict[str, Any]) -> dict[str, Any]:
    try:
        record, gate = run_plan(case)
    except (CaseValidationError, FactsError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except GateFailure as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "gate failed", "failed": exc.gate["failed"],
                    "review_id": exc.record["review_id"]},
        ) from exc
    return {"review_id": record["review_id"], "status": record["status"],
            "gates": gate["checks_count"], "topics": record["topic_count"]}


@app.get("/reports")
def list_reports() -> dict[str, Any]:
    return {"rows": _store().list(), "stats": _store().summary()}


@app.get("/reports/{review_id}")
def get_report(review_id: str) -> dict[str, Any]:
    return _row(review_id)


@app.get("/reports/{review_id}/page", response_class=HTMLResponse)
def get_page(request: Request, review_id: str) -> HTMLResponse:
    row = _row(review_id)
    return templates.TemplateResponse(
        request=request,
        name="card.html",
        context={"row": row, "gates": spec.GATE_CHECKS, "diff": spec.DIFFERENCE},
    )


@app.get("/reports/{review_id}/sheet", response_class=PlainTextResponse)
def get_sheet(review_id: str) -> PlainTextResponse:
    return PlainTextResponse(_row(review_id)["markdown"], media_type="text/markdown; charset=utf-8")


@app.post("/reports/{review_id}/edits")
def edit_report(review_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    try:
        record = apply_edits(review_id, patch)
    except PlanNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConfirmedVersionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except EditsRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TamperError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"review_id": record["review_id"], "version": record["version"],
            "status": record["status"]}


@app.post("/reports/{review_id}/confirm")
def confirm_report(review_id: str) -> dict[str, Any]:
    try:
        row = confirm_plan(review_id)
    except PlanNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TamperError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"review_id": row["review_id"], "status": row["status"]}


@app.post("/sample")
def sample() -> dict[str, Any]:
    case = json.loads(SAMPLE.read_text(encoding="utf-8"))
    try:
        record, gate = run_plan(case)
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except GateFailure as exc:
        raise HTTPException(status_code=422, detail={"failed": exc.gate["failed"]}) from exc
    return {"review_id": record["review_id"], "status": record["status"],
            "gates": gate["checks_count"], "topics": record["topic_count"]}


@app.get("/workbench", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="workbench.html",
        context={
            "title": "离职预警 · 总览",
            "version": __version__,
            "difference": spec.DIFFERENCE,
            "stats": _store().summary(),
        },
    )


@app.get("/intake", response_class=HTMLResponse)
def intake_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request, name="intake.html", context={"title": "录入", "version": __version__}
    )


@app.get("/reports-page", response_class=HTMLResponse)
def reports_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="reports.html",
        context={"title": "报告", "version": __version__, "rows": _store().list()},
    )


@app.get("/agent", response_class=HTMLResponse)
def agent_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request, name="agent.html", context={"title": "模型助手", "version": __version__}
    )


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    view = ai_settings.settings_view()
    return templates.TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "title": "设置",
            "version": __version__,
            "view": json.dumps(view, ensure_ascii=False),
        },
    )


@app.get("/about", response_class=HTMLResponse)
def about_page(request: Request) -> HTMLResponse:
    checks = [{"name": name, "desc": ""} for name in spec.CHECK_IDS]
    return templates.TemplateResponse(
        request=request,
        name="about.html",
        context={
            "title": "可靠性",
            "version": __version__,
            "model_task": spec.MODEL_TASK,
            "checks": checks,
        },
    )


@app.get("/sample-case")
def sample_case() -> dict[str, Any]:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@app.get("/api/settings")
def settings_view() -> dict[str, Any]:
    return ai_settings.settings_view()


@app.post("/api/settings")
def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return ai_settings.save_settings(
            str(payload.get("base_url", "")),
            str(payload.get("model", "")),
            payload.get("api_key") or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/settings/clear")
def clear_settings() -> dict[str, Any]:
    return ai_settings.clear_key()


@app.post("/api/settings/probe")
def probe_settings() -> dict[str, Any]:
    try:
        return ai_settings.probe_saved()
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/agent/reports")
def agent_report(case: dict[str, Any]) -> dict[str, Any]:
    try:
        record = run_agent_plan(case)
    except (CaseValidationError, FactsError, PlanError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except GateFailure as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "gate failed", "failed": exc.gate["failed"],
                    "review_id": exc.record["review_id"]},
        ) from exc
    plan = record.get("agent_plan") or {}
    return {
        "review_id": record["review_id"],
        "status": record["status"],
        "steps": plan.get("summary", {}).get("step_count", 0),
        "tools": plan.get("summary", {}).get("tools", []),
        "plan_sha256": record.get("plan_sha256", ""),
        "final_sha256": record.get("final_sha256", ""),
        "page": f"/reports/{record['review_id']}/page",
    }


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "gates": str(spec.GATE_CHECKS)}
