"""Deterministic rule scoring for the retention-risk review plan."""
from __future__ import annotations

from datetime import date
from typing import Any

from retention_risk.domain import spec


class FactsError(ValueError):
    """Raised when the case does not carry usable authorized signals."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FactsError(f"{field} must be a non-empty string")
    return value.strip()


def _iso_date(value: Any, field: str) -> date:
    text = _text(value, field)
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise FactsError(f"{field} must be an ISO date") from exc


def _number(value: Any, field: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FactsError(f"{field} must be a number")
    if not low <= float(value) <= high:
        raise FactsError(f"{field} must be between {low} and {high}")
    return float(value)


def _employee(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FactsError("facts.employee must be an object")
    hire = _iso_date(raw.get("hire_date"), "facts.employee.hire_date")
    months = _number(raw.get("months_in_role"), "facts.employee.months_in_role", 0, 600)
    return {
        "employee_id": _text(raw.get("employee_id"), "facts.employee.employee_id"),
        "role": _text(raw.get("role"), "facts.employee.role"),
        "level": _text(raw.get("level"), "facts.employee.level"),
        "hire_date": hire.isoformat(),
        "months_in_role": int(months),
    }


def _signals(raw: Any, as_of: date) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise FactsError("facts.signals must be a non-empty array")
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        field = f"facts.signals[{index}]"
        if not isinstance(item, dict):
            raise FactsError(f"{field} must be an object")
        signal_id = _text(item.get("signal_id"), f"{field}.signal_id")
        if signal_id in seen:
            raise FactsError(f"{field}.signal_id duplicated: {signal_id}")
        seen.add(signal_id)
        dimension = _text(item.get("dimension"), f"{field}.dimension")
        if dimension not in spec.DIMENSIONS:
            raise FactsError(f"{field}.dimension must be one of {spec.DIMENSIONS}")
        label = _text(item.get("label"), f"{field}.label")
        unit = _text(item.get("unit"), f"{field}.unit")
        value = _number(item.get("value"), f"{field}.value", 0, 10000)
        taken = _iso_date(item.get("as_of"), f"{field}.as_of")
        if taken > as_of:
            raise FactsError(f"{field}.as_of must not be in the future")
        origin = _text(item.get("origin"), f"{field}.origin")
        rows.append(
            {
                "signal_id": signal_id,
                "dimension": dimension,
                "dimension_label": spec.DIMENSION_LABELS[dimension],
                "label": label,
                "unit": unit,
                "value": value,
                "as_of": taken.isoformat(),
                "origin": origin,
                "age_days": (as_of - taken).days,
                "authorized": spec.AUTHORIZED_MARK in origin,
            }
        )
    return rows


def _notes(raw: Any) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise FactsError("facts.context_notes must be an array")
    rows: list[dict[str, str]] = []
    for index, item in enumerate(raw):
        field = f"facts.context_notes[{index}]"
        if not isinstance(item, dict):
            raise FactsError(f"{field} must be an object")
        rows.append(
            {
                "note_id": _text(item.get("note_id"), f"{field}.note_id"),
                "text": _text(item.get("text"), f"{field}.text"),
            }
        )
    return rows


def _band(dimension: str, value: float) -> int:
    for lower, score in spec.BANDS[dimension]:
        if value >= lower:
            return score
    return 0


def _dimensions(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for dimension in spec.DIMENSIONS:
        members = [item for item in signals if item["dimension"] == dimension]
        if not members:
            continue
        weight = spec.WEIGHTS[dimension]
        scores = [round(item["band"] * weight, 1) for item in members]
        band = max(item["band"] for item in members)
        rows.append(
            {
                "dimension": dimension,
                "dimension_label": spec.DIMENSION_LABELS[dimension],
                "weight": weight,
                "score": max(scores),
                "band": band,
                "band_label": spec.BAND_LABELS[band],
                "signal_ids": [item["signal_id"] for item in members],
                "signal_count": len(members),
            }
        )
    return rows


def _risk_level(total: float) -> str:
    if total >= spec.RISK_HIGH:
        return "高"
    if total >= spec.RISK_MEDIUM:
        return "中"
    return "低"


def _topics(dimensions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in dimensions:
        if item["score"] <= 0:
            continue
        rows.append(
            {
                "topic_id": item["dimension"],
                "dimension": item["dimension"],
                "dimension_label": item["dimension_label"],
                "score": item["score"],
                "band_label": item["band_label"],
                "signal_ids": list(item["signal_ids"]),
                "reason": (
                    f"议题 {item['dimension']}（{item['dimension_label']}）累计 {item['score']} 分"
                    f"（{item['band_label']}），涉及信号 {'/'.join(item['signal_ids'])}，"
                    "需人工核实后再决定是否沟通。"
                ),
            }
        )
    return rows


def _problems(
    signals: list[dict[str, Any]],
    dimensions: list[dict[str, Any]],
    notes: list[dict[str, str]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in signals:
        if not item["authorized"]:
            rows.append(
                {
                    "code": "B-ORIGIN",
                    "severity": "阻断",
                    "signal_id": item["signal_id"],
                    "dimension": item["dimension"],
                    "reason": f"{item['signal_id']} 来源「{item['origin']}」未见授权标记，需补授权",
                }
            )
        if item["age_days"] > spec.STALE_DAYS:
            rows.append(
                {
                    "code": "R-STALE",
                    "severity": "提醒",
                    "signal_id": item["signal_id"],
                    "dimension": item["dimension"],
                    "reason": f"{item['signal_id']} 记录日 {item['as_of']}，{item['age_days']} 天",
                }
            )
    for item in dimensions:
        if (
            item["signal_count"] <= spec.SPARSE_MIN_SIGNALS
            and item["band"] >= spec.BAND_SIGNIFICANT
        ):
            rows.append(
                {
                    "code": "R-SPARSE",
                    "severity": "提醒",
                    "signal_id": item["signal_ids"][0],
                    "dimension": item["dimension"],
                    "reason": f"{item['dimension_label']}单条信号即达{item['band_label']}，证据薄",
                }
            )
    if not notes:
        rows.append(
            {
                "code": "R-NO-CONTEXT",
                "severity": "提醒",
                "signal_id": "",
                "dimension": "",
                "reason": "缺少用户授权背景记录，议题只能依据量化信号",
            }
        )
    return rows


def _stance(blocking: int, total: float) -> dict[str, str]:
    if blocking:
        return {"key": "blocked", "label": spec.STANCE_LABELS["blocked"], "tone": "bad"}
    if total >= spec.RISK_HIGH:
        return {"key": "high", "label": spec.STANCE_LABELS["high"], "tone": "warn"}
    if total >= spec.RISK_MEDIUM:
        return {"key": "medium", "label": spec.STANCE_LABELS["medium"], "tone": "info"}
    return {"key": "low", "label": spec.STANCE_LABELS["low"], "tone": "ok"}


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    facts = case.get("facts")
    if not isinstance(facts, dict):
        raise FactsError("facts must be an object")
    as_of = _iso_date(facts.get("as_of"), "facts.as_of")
    employee = _employee(facts.get("employee"))
    signals = _signals(facts.get("signals"), as_of)
    notes = _notes(facts.get("context_notes"))
    for item in signals:
        item["band"] = _band(item["dimension"], item["value"])
        item["band_label"] = spec.BAND_LABELS[item["band"]]
        item["weighted"] = round(item["band"] * spec.WEIGHTS[item["dimension"]], 1)
    dimensions = _dimensions(signals)
    total = round(sum(item["score"] for item in dimensions), 1)
    topics = _topics(dimensions)
    problems = _problems(signals, dimensions, notes)
    blocking = sum(1 for item in problems if item["severity"] == "阻断")
    verify = [item["signal_id"] for item in signals if item["band"] >= spec.VERIFY_BAND]
    return {
        "as_of": as_of.isoformat(),
        "employee": employee,
        "signals": signals,
        "context_notes": notes,
        "dimensions": dimensions,
        "total_score": total,
        "risk_level": _risk_level(total),
        "topics": topics,
        "topic_ids": [item["topic_id"] for item in topics],
        "verify_needed": verify,
        "problems": problems,
        "stance": _stance(blocking, total),
        "counts": {
            "signals": len(signals),
            "signals_authorized": sum(1 for item in signals if item["authorized"]),
            "signals_pending": sum(1 for item in signals if not item["authorized"]),
            "dimensions_with_score": len(topics),
            "topics": len(topics),
            "problems": len(problems),
            "blocking": blocking,
            "reminders": len(problems) - blocking,
            "verify_needed": len(verify),
        },
    }
