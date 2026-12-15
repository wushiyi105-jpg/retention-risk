"""Deterministic validation, orchestration and persistence for retention_risk."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from retention_risk.domain import spec
from retention_risk.domain.facts import FactsError, build_facts
from retention_risk.domain.gate import check_output
from retention_risk.domain.model import (
    HttpTransport,
    ModelConfig,
    ModelOutputError,
    build_agent_messages,
    generate,
    parse_decision_text,
    parse_envelope,
    parse_output,
    resolve_config,
)
from retention_risk.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    validate_plan,
)
from retention_risk.domain.plan import run_agent_plan as run_tool_plan
from retention_risk.domain.render import render_markdown
from retention_risk.domain.store import PlanStore
from retention_risk.domain.tools import TOOL_STEP_LIMIT, TOOL_VERSION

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


def _review_id(input_sha256: str, version: int, output: dict[str, Any], stage: str) -> str:
    digest = _digest(
        {"input": input_sha256, "version": version, "output": output, "stage": stage}
    )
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


def _model_meta(
    config: ModelConfig | None, *, requests: int = 0, source: str = ""
) -> dict[str, Any]:
    if config is None:
        return {
            "source": source or "callback",
            "base_url": "",
            "model": "",
            "timeout": None,
            "api_key_present": False,
            "http_requests": requests,
        }
    return {
        "source": source or "effective_config",
        "base_url": config.base_url,
        "model": config.model,
        "timeout": config.timeout,
        "api_key_present": bool(config.api_key.strip()),
        "http_requests": requests,
    }


def _digests(
    *,
    input_sha: str,
    output: dict[str, Any],
    original_output: dict[str, Any],
    model_output: dict[str, Any],
    facts: dict[str, Any],
    gate: dict[str, Any],
    plan: dict[str, Any] | None,
    stage: str,
    edited: bool,
    edit_log: list[dict[str, Any]],
    model_meta: dict[str, Any],
    version: int,
) -> dict[str, Any]:
    plan_sha = _digest(plan) if plan else ""
    final = _digest(
        {
            "input": input_sha,
            "version": version,
            "stage": stage,
            "edited": edited,
            "edit_log": edit_log,
            "output": output,
            "original_output": original_output,
            "model_output": model_output,
            "facts": facts,
            "gate": gate,
            "plan": plan,
            "model_meta": model_meta,
        }
    )
    return {
        "input_sha256": input_sha,
        "original_output_sha256": _digest(original_output),
        "model_output_sha256": _digest(model_output),
        "output_sha256": _digest(output),
        "gate_sha256": _digest(gate),
        "plan_sha256": plan_sha,
        "edit_log_sha256": _digest(edit_log),
        "model_meta_sha256": _digest(model_meta),
        "final_sha256": final,
    }


def assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    gate: dict[str, Any],
    version: int = 1,
    status: str = "model_validated",
    plan: dict[str, Any] | None = None,
    *,
    draft: dict[str, Any] | None = None,
    original_output: dict[str, Any] | None = None,
    model_output: dict[str, Any] | None = None,
    stage: str | None = None,
    edited: bool = False,
    edit_log: list[dict[str, Any]] | None = None,
    model_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    validate_case(case)
    case = copy.deepcopy(case)
    facts = copy.deepcopy(facts)
    output = copy.deepcopy(output)
    gate = copy.deepcopy(gate)
    plan = copy.deepcopy(plan) if plan else None
    draft = copy.deepcopy(draft) if draft else build_draft(case)
    original_output = copy.deepcopy(
        output if original_output is None else original_output
    )
    model_output = copy.deepcopy(output if model_output is None else model_output)
    stage = stage or ("agent" if plan else "base")
    if stage not in {"base", "agent"}:
        raise ValueError("stage must be base or agent")
    edit_log = copy.deepcopy(edit_log or [])
    edited = bool(edited or edit_log)
    model_meta = copy.deepcopy(model_meta or {})
    input_sha = canonical_digest(case)
    review_id = _review_id(input_sha, version, output, stage)
    digests = _digests(
        input_sha=input_sha,
        output=output,
        original_output=original_output,
        model_output=model_output,
        facts=facts,
        gate=gate,
        plan=plan,
        stage=stage,
        edited=edited,
        edit_log=edit_log,
        model_meta=model_meta,
        version=version,
    )
    render_meta = {
        "stage": stage,
        "edited": edited,
        "original_output_sha256": digests["original_output_sha256"],
        "model_output_sha256": digests["model_output_sha256"],
        "plan_sha256": digests["plan_sha256"],
        "final_sha256": digests["final_sha256"],
        "edit_log": edit_log,
    }
    markdown = render_markdown(
        {**case, "review_id": review_id}, facts, output, render_meta
    )
    proof = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    digests["markdown_sha256"] = proof
    marks = copy.deepcopy(gate)
    if plan:
        marks["agent_plan"] = copy.deepcopy(plan)
        marks["plan_sha256"] = digests["plan_sha256"]
    marks["final_sha256"] = digests["final_sha256"]
    marks["stage"] = stage
    marks["edited"] = edited
    record: dict[str, Any] = {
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
        "edits": edit_log,
        "edit_log": edit_log,
        "facts": facts,
        "case": case,
        "draft": draft,
        "original_output": original_output,
        "model_output": model_output,
        "gate": gate,
        "plan": plan,
        "digests": digests,
        "stage": stage,
        "edited": edited,
        "model_meta": model_meta,
        "proof": proof,
    }
    if plan:
        record["agent_plan"] = copy.deepcopy(plan)
        record["plan_sha256"] = digests["plan_sha256"]
        record["final_sha256"] = digests["final_sha256"]
    return record


def _write_evidence(record: dict[str, Any], gate: dict[str, Any], requests: int) -> Path | None:
    target = os.environ.get("RETENTION_RISK_SYNTHETIC_EVIDENCE", "").strip()
    if not target or not gate["passed"]:
        return None
    facts = record["facts"]
    payload = {
        "synthetic": True,
        "model_run_status": record["status"],
        "stage": record.get("stage", "base"),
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
        "digests": record.get("digests", {}),
        "summary_length": len(record["payload"]["summary"]),
        "topics": len(record["payload"]["topics"]),
        "plan_bytes": len(record["markdown"].encode("utf-8")),
    }
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _extract_decision(envelope: dict[str, Any]) -> dict[str, Any]:
    content = parse_envelope(envelope)
    return parse_decision_text(content)


def _resolve_store(store: Any) -> PlanStore:
    if isinstance(store, PlanStore):
        return store
    return PlanStore(store)


def run_agent_plan(
    case: dict[str, Any],
    decide: Any = None,
    transport: Any = None,
    store: PlanStore | Path | str | None = None,
    config: ModelConfig | None = None,
) -> dict[str, Any]:
    """Runtime model reads authorized signals via tools, then submits the plan."""
    validate_case(case)
    facts = build_facts(case)
    source_refs = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    if decide is None:
        if transport is None:
            if config is None:
                config = resolve_config()
            transport = HttpTransport(config)

        def default_decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
            tools = json.dumps(state["tools"], ensure_ascii=False)
            history = json.dumps(trace, ensure_ascii=False, default=str)
            feedback = str(state.get("feedback", "")).strip()
            feedback_line = f"上一轮反馈：{feedback}\n" if feedback else ""
            instruction = (
                "这是 agent 取证模式。初始上下文只有程序硬事实和议题目标，不含信号明细、"
                "问题码明细、背景记录和来源清单，必须自己调用只读工具取证。\n"
                "写议题前先调用 signal_detail 读取该议题每条信号的标签、数值、分档与授权；"
                "写 checks 与 risks 前调用 problem_detail 查看阻断与提醒；"
                "需要背景记录或来源时调用 source_lookup。\n"
                "每步只输出一个 JSON 对象，不得把多个 tool 决策拼在一条消息里：\n"
                '调用工具时：{"action":"tool","tool":"工具名","args":{...},"reason":"为什么查"}\n'
                '给出终稿时：{"action":"final","output":{"summary":"...","topics":[...],'
                '"checks":[...],"risks":[...]},"reason":"结论"}\n'
                f"可用工具：{tools}\n已执行步骤：{history}\n"
                f"{feedback_line}"
                f"当前是第 {state['step']} 步，最多 {TOOL_STEP_LIMIT} 步。"
                "至少成功调用两个不同工具后才能给终稿；终稿必须通过全部 20 项确定性门禁。"
            )
            envelope = transport.post(
                build_agent_messages(facts) + [{"role": "user", "content": instruction}]
            )
            try:
                return _extract_decision(envelope)
            except ModelOutputError as exc:
                # Route malformed JSON through the normal rejection loop so the
                # next step can repair the decision without aborting the run.
                return {"action": "invalid", "reason": f"上一轮 JSON 无法解析：{exc}"}

        decide = default_decide

    output, trace = run_tool_plan(facts, source_refs, decide)
    gate = check_output(output, facts)
    plan = {
        "tool_version": TOOL_VERSION,
        "step_limit": TOOL_STEP_LIMIT,
        "trace": trace,
        "summary": plan_summary(trace),
        "explanation": explain_trace(trace),
        "http_requests": getattr(transport, "requests_made", 0),
    }
    validate_plan(facts, source_refs, plan, output, output)
    meta_source = "callback" if transport is None else "injected_transport"
    model_meta = _model_meta(
        config,
        requests=plan["http_requests"],
        source="effective_config" if config is not None else meta_source,
    )
    record = assemble(
        case,
        facts,
        output,
        gate,
        plan=plan,
        status="model_validated" if gate["passed"] else "gate_failed",
        stage="agent",
        original_output=output,
        model_output=output,
        model_meta=model_meta,
    )
    record["requests"] = plan["http_requests"]
    _resolve_store(store).save(record)
    if not gate["passed"]:
        raise GateFailure(gate, record)
    _write_evidence(record, gate, plan["http_requests"])
    return record


def run_plan(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    store: PlanStore | Path | str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    validate_case(case)
    facts = build_facts(case)
    config = config or resolve_config()
    output, requests = generate(config, facts)
    gate = check_output(output, facts)
    status = "model_validated" if gate["passed"] else "gate_failed"
    model_meta = _model_meta(config, requests=requests, source="effective_config")
    record = assemble(
        case,
        facts,
        output,
        gate,
        status=status,
        stage="base",
        original_output=output,
        model_output=output,
        model_meta=model_meta,
    )
    record["requests"] = requests
    _resolve_store(store).save(record)
    if not gate["passed"]:
        raise GateFailure(gate, record)
    _write_evidence(record, gate, requests)
    return record, gate


def _validate_edit_log(
    model_output: dict[str, Any],
    payload: dict[str, Any],
    edit_log: list[dict[str, Any]],
    facts: dict[str, Any],
) -> None:
    if not isinstance(edit_log, list) or not edit_log:
        raise TamperError("edited record lacks an edit log")
    current = copy.deepcopy(model_output)
    for index, entry in enumerate(edit_log, start=1):
        if not isinstance(entry, dict):
            raise TamperError(f"edit log entry {index} is not an object")
        fields = entry.get("fields")
        keys = entry.get("keys")
        before = entry.get("before")
        after = entry.get("after")
        if not isinstance(fields, list) or not fields:
            raise TamperError(f"edit log entry {index} has no fields")
        if keys is not None and keys != fields:
            raise TamperError(f"edit log entry {index} keys/fields differ")
        if not isinstance(before, dict) or not isinstance(after, dict):
            raise TamperError(f"edit log entry {index} lacks before/after values")
        if sorted(before) != sorted(fields) or sorted(after) != sorted(fields):
            raise TamperError(f"edit log entry {index} values do not match fields")
        if not isinstance(entry.get("at"), str) or not entry["at"].strip():
            raise TamperError(f"edit log entry {index} lacks timestamp")
        if entry.get("before_sha256") != _digest(before):
            raise TamperError(f"edit log entry {index} before digest mismatch")
        if entry.get("after_sha256") != _digest(after):
            raise TamperError(f"edit log entry {index} after digest mismatch")
        for field in fields:
            if current.get(field) != before[field]:
                raise TamperError(f"edit log entry {index} before value mismatch: {field}")
        current.update(after)
        try:
            parse_output(json.dumps(current, ensure_ascii=False))
        except Exception as exc:
            raise TamperError(f"edit log entry {index} output shape is invalid") from exc
        gate = check_output(current, facts)
        if not gate["passed"]:
            raise TamperError(f"edit log entry {index} no longer passes gates")
    if current != payload:
        raise TamperError("edit log does not reproduce the current payload")


def _validate_stored(row: dict[str, Any]) -> None:
    case = row.get("case")
    if not isinstance(case, dict):
        raise TamperError("stored record lacks the original case")
    try:
        validate_case(case)
        draft = build_draft(case)
        facts = build_facts(case)
    except (CaseValidationError, FactsError) as exc:
        raise TamperError(f"stored case is invalid: {exc}") from exc
    if row.get("draft") != draft:
        raise TamperError("stored draft does not match the original case")
    if row.get("case_id") != case["case_id"] or row.get("title") != case["title"]:
        raise TamperError("stored identifiers do not match the original case")
    if row.get("sources") != case["sources"]:
        raise TamperError("stored sources do not match the original case")
    input_sha = canonical_digest(case)
    if row.get("input_sha256") != input_sha:
        raise TamperError("stored input digest does not match the original case")
    if row.get("facts") != facts:
        raise TamperError("stored facts do not match a fresh rebuild")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        raise TamperError("stored payload is not an object")
    gate = check_output(payload, facts)
    if row.get("gate") != gate:
        raise TamperError("stored gate does not match a fresh evaluation")
    marks = row.get("marks")
    if not isinstance(marks, dict):
        raise TamperError("stored marks are missing")
    for key in ("passed", "checks", "checks_count", "failed"):
        if marks.get(key) != gate.get(key):
            raise TamperError(f"stored marks.{key} does not match the fresh gate")
    status = row.get("status")
    if gate["passed"] and status == "gate_failed":
        raise TamperError("stored status says gate_failed but the gates pass")
    if not gate["passed"] and status != "gate_failed":
        raise TamperError("stored status does not reflect a failed gate")
    original_output = row.get("original_output")
    model_output = row.get("model_output")
    if not isinstance(original_output, dict) or not isinstance(model_output, dict):
        raise TamperError("stored original/model output is missing")
    stage = row.get("stage")
    plan = row.get("plan")
    normalized_sources = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    if stage == "agent":
        if not isinstance(plan, dict):
            raise TamperError("agent record lacks a plan")
        try:
            validate_plan(facts, normalized_sources, plan, original_output, model_output)
        except PlanError as exc:
            raise TamperError(f"agent plan no longer validates: {exc}") from exc
        if marks.get("agent_plan") != plan:
            raise TamperError("stored marks plan does not match the top-level plan")
    elif stage == "base":
        if plan is not None:
            raise TamperError("base record unexpectedly carries a plan")
    else:
        raise TamperError("stored stage is invalid")
    edited = bool(row.get("edited"))
    edit_log = row.get("edit_log") or []
    if not edited:
        if edit_log:
            raise TamperError("unedited record carries an edit log")
        if payload != model_output or payload != original_output:
            raise TamperError("unedited payload differs from the model draft")
    else:
        _validate_edit_log(model_output, payload, edit_log, facts)
    if row.get("edits") != edit_log:
        raise TamperError("legacy edits list does not match the edit log")
    expected_digests = _digests(
        input_sha=input_sha,
        output=payload,
        original_output=original_output,
        model_output=model_output,
        facts=facts,
        gate=gate,
        plan=plan if isinstance(plan, dict) else None,
        stage=stage,
        edited=edited,
        edit_log=edit_log,
        model_meta=row.get("model_meta") or {},
        version=row.get("version", 1),
    )
    expected_digests["markdown_sha256"] = hashlib.sha256(
        row.get("markdown", "").encode("utf-8")
    ).hexdigest()
    expected_review_id = _review_id(
        input_sha, row.get("version", 1), payload, stage
    )
    if row.get("review_id") != expected_review_id:
        raise TamperError("stored review id does not match its content")
    if marks.get("final_sha256") != expected_digests["final_sha256"]:
        raise TamperError("stored final digest marker mismatch")
    if marks.get("stage") != stage or bool(marks.get("edited")) != edited:
        raise TamperError("stored stage/edited marker mismatch")
    if plan is not None and marks.get("plan_sha256") != expected_digests["plan_sha256"]:
        raise TamperError("stored plan digest marker mismatch")
    if row.get("digests") != expected_digests:
        raise TamperError("stored digests do not match the record")
    if row.get("proof") != expected_digests["markdown_sha256"]:
        raise TamperError("stored markdown proof mismatch")
    render_meta = {
        "stage": stage,
        "edited": edited,
        "original_output_sha256": expected_digests["original_output_sha256"],
        "model_output_sha256": expected_digests["model_output_sha256"],
        "plan_sha256": expected_digests["plan_sha256"],
        "final_sha256": expected_digests["final_sha256"],
        "edit_log": edit_log,
    }
    rendered = render_markdown(
        {**case, "review_id": row.get("review_id", "")},
        facts,
        payload,
        render_meta,
    )
    if rendered != row.get("markdown"):
        raise TamperError("stored markdown does not match a fresh render")
    if row.get("topic_count") != facts["counts"]["topics"]:
        raise TamperError("stored topic count mismatch")
    if row.get("blocking") != facts["counts"]["blocking"]:
        raise TamperError("stored blocking count mismatch")


def apply_edits(
    review_id: str, patch: dict[str, Any], store: PlanStore | None = None
) -> dict[str, Any]:
    store = store or PlanStore()
    row = store.get(review_id)
    if row is None:
        raise PlanNotFound(review_id)
    _validate_stored(row)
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
    if merged == row["payload"]:
        return row
    fields = sorted(patch)
    before = {key: row["payload"].get(key) for key in fields}
    after = {key: merged.get(key) for key in fields}
    entry = {
        "at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "fields": fields,
        "keys": fields,
        "before": before,
        "after": after,
        "before_sha256": _digest(before),
        "after_sha256": _digest(after),
    }
    edit_log = [*row["edit_log"], entry]
    record = assemble(
        row["case"],
        row["facts"],
        merged,
        gate,
        version=row["version"] + 1,
        status="edited",
        plan=row.get("plan"),
        draft=row["draft"],
        original_output=row["original_output"],
        model_output=row["model_output"],
        stage=row["stage"],
        edited=True,
        edit_log=edit_log,
        model_meta=row["model_meta"],
    )
    store.save(record)
    return record


def confirm_plan(review_id: str, store: PlanStore | None = None) -> dict[str, Any]:
    store = store or PlanStore()
    row = store.get(review_id)
    if row is None:
        raise PlanNotFound(review_id)
    try:
        _validate_stored(row)
    except (CaseValidationError, FactsError, PlanError) as exc:
        raise TamperError(f"{review_id} stored record is invalid: {exc}") from exc
    if row["status"] == "confirmed":
        return row
    record = {**row, "status": "confirmed"}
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