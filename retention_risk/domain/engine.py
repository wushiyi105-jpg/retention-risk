"""Deterministic validation, orchestration and persistence for retention_risk."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from retention_risk.domain import spec
from retention_risk.domain.facts import FactsError, build_facts
from retention_risk.domain.gate import check_output
from retention_risk.domain.model import HttpTransport, ModelConfig, build_messages, generate
from retention_risk.domain.plan import PlanError, plan_summary, replay_tools
from retention_risk.domain.plan import run_agent_plan as run_tool_plan
from retention_risk.domain.render import render_markdown
from retention_risk.domain.store import PlanStore
from retention_risk.domain.tools import TOOL_STEP_LIMIT

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")
ARTIFACT_KIND = spec.ARTIFACT_KIND
MODEL_TASK = spec.MODEL_TASK

EDITABLE_KEYS = spec.OUTPUT_KEYS


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


class PlanNotFound(KeyError):
    """Raised when a review id is unknown."""


class ConfirmedVersionError(RuntimeError):
    """Raised when editing a confirmed version."""


class EditsRejected(ValueError):
    """Raised when an edit patch carries unknown keys or breaks the gates."""


class GateFailure(RuntimeError):
    """Raised when the model output fails one or more gates."""

    def __init__(self, gate: dict[str, Any], record: dict[str, Any]) -> None:
        super().__init__(f"gate failed: {gate['failed']}")
        self.gate = gate
        self.record = record


class TamperError(RuntimeError):
    """Raised when a stored plan no longer matches its proof digest."""


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, (dict, list)) or not facts:
        raise CaseValidationError("facts must be a non-empty object or array")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _review_id(input_sha256: str, version: int, output: dict[str, Any]) -> str:
    digest = _digest({"input": input_sha256, "version": version, "output": output})
    return "RR-" + digest[:12].upper()


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    facts = case["facts"]
    source_refs = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    return {
        "schema_version": "0.1",
        "case_id": case["case_id"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": {
            "fact_groups": len(facts),
            "source_count": len(source_refs),
            "source_versions": sorted({item["version"] for item in source_refs}),
        },
        "source_refs": source_refs,
        "notice": (
            "阶段 A 仅完成输入校验与草稿壳；正式结果必须由运行时模型基于上述事实和来源生成，"
            "并经 schema、数字与引用校验后由用户确认保存。"
        ),
    }


def assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    gate: dict[str, Any],
    version: int = 1,
    status: str = "model_validated",
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    review_id = _review_id(input_sha, version, output)
    markdown = render_markdown({**case, "review_id": review_id}, facts, output)
    marks = dict(gate)
    if plan:
        marks["agent_plan"] = plan
    record = {
        "review_id": review_id,
        "case_id": case["case_id"],
        "title": case["title"],
        "sources": case["sources"],
        "input_sha256": input_sha,
        "version": version,
        "status": status,
        "topic_count": facts["counts"]["topics"],
        "blocking": facts["counts"]["blocking"],
        "payload": output,
        "marks": marks,
        "markdown": markdown,
        "edits": [],
        "facts": facts,
        "proof": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
    }
    if plan:
        record["agent_plan"] = plan
        record["plan_sha256"] = _digest(plan)
        record["final_sha256"] = _digest(
            {
                "input": input_sha,
                "output": output,
                "gate": {"passed": gate["passed"], "failed": gate["failed"]},
                "plan": plan,
            }
        )
        marks["plan_sha256"] = record["plan_sha256"]
        marks["final_sha256"] = record["final_sha256"]
    return record


def _write_evidence(record: dict[str, Any], gate: dict[str, Any], requests: int) -> Path | None:
    target = os.environ.get("RETENTION_RISK_SYNTHETIC_EVIDENCE", "").strip()
    if not target or not gate["passed"]:
        return None
    facts = record["facts"]
    payload = {
        "synthetic": True,
        "model_run_status": record["status"],
        "http_requests": requests,
        "gate_passed": gate["passed"],
        "gate_checks": gate["checks_count"],
        "gate_failed": gate["failed"],
        "counts": facts["counts"],
        "dimensions": [
            {"dimension": item["dimension"], "score": item["score"], "band": item["band"]}
            for item in facts["dimensions"]
        ],
        "total_score": facts["total_score"],
        "risk_level": facts["risk_level"],
        "stance": facts["stance"],
        "topic_ids": [item["topic_id"] for item in facts["topics"]],
        "problems": [
            {"code": item["code"], "severity": item["severity"], "signal_id": item["signal_id"]}
            for item in facts["problems"]
        ],
        "signal_ids": [item["signal_id"] for item in facts["signals"]],
        "review_id": record["review_id"],
        "digests": {
            "input_sha256": record["input_sha256"],
            "final_sha256": record.get("final_sha256") or record["proof"],
            "review_id": record["review_id"],
            "plan_sha256": record.get("plan_sha256", ""),
        },
        "summary_length": len(record["payload"]["summary"]),
        "topics": len(record["payload"]["topics"]),
        "plan_bytes": len(record["markdown"].encode("utf-8")),
    }
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _extract_decision(envelope: dict[str, Any]) -> dict[str, Any]:
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise PlanError("model response has no choices")
    content = choices[0].get("message", {}).get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise PlanError("model response content is empty")
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError as exc:
        raise PlanError(f"model decision is not JSON: {exc}") from exc


def run_agent_plan(
    case: dict[str, Any],
    decide: Any = None,
    transport: Any = None,
    store: PlanStore | None = None,
    config: ModelConfig | None = None,
) -> dict[str, Any]:
    """Runtime model reads authorized signals via tools, then submits the plan."""
    validate_case(case)
    store = store or PlanStore()
    facts = build_facts(case)
    source_refs = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    if decide is None:
        if transport is None:
            if config is None:
                config = ModelConfig.from_env()
            transport = HttpTransport(config)

        def default_decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
            tools = json.dumps(state["tools"], ensure_ascii=False)
            history = json.dumps(trace, ensure_ascii=False, default=str)
            instruction = (
                "你可以调用只读工具读取员工授权信号、维度、议题与问题证据，然后一次性给出最终留任沟通复核计划。"
                "每步只输出一个 JSON 对象：\n"
                '调用工具时：{"action":"tool","tool":"工具名","args":{...},"reason":"为什么查"}\n'
                '给出终稿时：{"action":"final","output":{summary,topics,checks,risks},"reason":"结论"}\n'
                f"可用工具：{tools}\n已执行步骤：{history}\n"
                f"当前是第 {state['step']} 步，最多 {TOOL_STEP_LIMIT} 步。"
                "至少先调用两个不同工具读取证据，再给终稿；终稿必须通过全部确定性门禁。"
            )
            envelope = transport.post(
                build_messages(facts) + [{"role": "user", "content": instruction}]
            )
            return _extract_decision(envelope)

        decide = default_decide

    output, trace = run_tool_plan(facts, source_refs, decide)
    gate = check_output(output, facts)
    plan = {
        "trace": trace,
        "summary": plan_summary(trace),
        "http_requests": getattr(transport, "requests_made", 0),
    }
    record = assemble(
        case,
        facts,
        output,
        gate,
        plan=plan,
        status="model_validated" if gate["passed"] else "gate_failed",
    )
    record["requests"] = plan["http_requests"]
    store.save(record)
    if not gate["passed"]:
        raise GateFailure(gate, record)
    _write_evidence(record, gate, plan["http_requests"])
    return record


def run_plan(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    store: PlanStore | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    validate_case(case)
    store = store or PlanStore()
    facts = build_facts(case)
    config = config or ModelConfig.from_env()
    output, requests = generate(config, facts)
    gate = check_output(output, facts)
    status = "model_validated" if gate["passed"] else "gate_failed"
    record = assemble(case, facts, output, gate, status=status)
    record["requests"] = requests
    store.save(record)
    if not gate["passed"]:
        raise GateFailure(gate, record)
    _write_evidence(record, gate, requests)
    return record, gate


def apply_edits(
    review_id: str, patch: dict[str, Any], store: PlanStore | None = None
) -> dict[str, Any]:
    store = store or PlanStore()
    row = store.get(review_id)
    if row is None:
        raise PlanNotFound(review_id)
    if row["status"] == "confirmed":
        raise ConfirmedVersionError(f"{review_id} is confirmed and cannot be edited")
    if not isinstance(patch, dict) or not patch:
        raise EditsRejected("patch must be a non-empty object")
    unknown = [key for key in patch if key not in EDITABLE_KEYS]
    if unknown:
        raise EditsRejected(f"unknown keys: {unknown}")
    merged = {**row["payload"], **patch}
    gate = check_output(merged, row["facts"])
    if not gate["passed"]:
        raise EditsRejected(f"edited plan fails gates: {gate['failed']}")
    version = row["version"] + 1
    case = {
        "case_id": row["case_id"],
        "title": row["title"],
        "context": "",
        "facts": {},
        "sources": row["sources"],
    }
    input_sha = row["input_sha256"]
    new_id = _review_id(input_sha, version, merged)
    markdown = render_markdown({**case, "review_id": new_id}, row["facts"], merged)
    record = {
        "review_id": new_id,
        "case_id": row["case_id"],
        "title": row["title"],
        "sources": row["sources"],
        "input_sha256": input_sha,
        "version": version,
        "status": "edited",
        "topic_count": row["facts"]["counts"]["topics"],
        "blocking": row["facts"]["counts"]["blocking"],
        "payload": merged,
        "marks": gate,
        "markdown": markdown,
        "edits": [*row["edits"], {"at": datetime.now().astimezone().isoformat(timespec="seconds"),
                                  "keys": sorted(patch)}],
        "facts": row["facts"],
        "proof": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
    }
    store.save(record)
    return record


def confirm_plan(review_id: str, store: PlanStore | None = None) -> dict[str, Any]:
    store = store or PlanStore()
    row = store.get(review_id)
    if row is None:
        raise PlanNotFound(review_id)
    actual = hashlib.sha256(row["markdown"].encode("utf-8")).hexdigest()
    if actual != row["proof"]:
        raise TamperError(f"{review_id} markdown changed after generation")
    plan = (row.get("marks") or {}).get("agent_plan") or {}
    if plan.get("trace"):
        try:
            replay_tools(row["facts"], row["sources"], plan["trace"])
        except PlanError as exc:
            raise TamperError(f"{review_id} tool observations changed: {exc}") from exc
    check = check_output(row["payload"], row["facts"])
    if not check["passed"]:
        raise TamperError(f"{review_id} payload no longer passes gates: {check['failed']}")
    if row["status"] == "confirmed":
        return row
    new_marks = dict(check)
    if plan:
        new_marks["agent_plan"] = plan
        for key in ("plan_sha256", "final_sha256"):
            if key in (row.get("marks") or {}):
                new_marks[key] = row["marks"][key]
    record = {**row, "status": "confirmed", "marks": new_marks,
              "proof": actual}
    store.save(record)
    return store.get(review_id) or record


__all__ = [
    "ARTIFACT_KIND",
    "MODEL_TASK",
    "CaseValidationError",
    "ConfirmedVersionError",
    "EditsRejected",
    "FactsError",
    "GateFailure",
    "PlanNotFound",
    "TamperError",
    "apply_edits",
    "assemble",
    "build_draft",
    "canonical_digest",
    "confirm_plan",
    "load_case",
    "run_plan",
    "run_agent_plan",
    "validate_case",
]
