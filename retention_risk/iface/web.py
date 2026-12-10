"""FastAPI entry point for retention_risk."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from retention_risk import __version__
from retention_risk.domain import spec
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
    run_plan,
)
from retention_risk.domain.model import (
    ModelConfigError,
    ModelHTTPError,
    ModelOutputError,
    ModelTimeout,
)
from retention_risk.domain.store import PlanStore

app = FastAPI(title="离职预警", version=__version__)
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
    store = _store()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "离职预警",
            "difference": spec.DIFFERENCE,
            "model_task": spec.MODEL_TASK,
            "artifact": spec.ARTIFACT_KIND,
            "stage": "B · 模型参与 + 20 项门禁",
            "stats": store.summary(),
            "rows": store.list(),
            "gates": spec.GATE_CHECKS,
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


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "gates": str(spec.GATE_CHECKS)}
