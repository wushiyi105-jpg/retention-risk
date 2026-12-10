"""Seven families, twenty gates for the retention-risk review plan."""
from __future__ import annotations

from typing import Any

from retention_risk.domain import spec


def _length_ok(text: Any, low: int, high: int) -> bool:
    return isinstance(text, str) and low <= len(text.strip()) <= high


def _topic_text(topic: dict[str, Any]) -> str:
    parts = [
        topic.get("ask", ""),
        topic.get("verify", ""),
        topic.get("watch_for", ""),
        topic.get("reason", ""),
    ]
    return "\n".join(part for part in parts if isinstance(part, str))


def _all_text(output: dict[str, Any]) -> str:
    parts = [output.get("summary", "")]
    for topic in output.get("topics", []):
        if isinstance(topic, dict):
            parts.append(_topic_text(topic))
    for key in ("checks", "risks"):
        parts.extend(item for item in output.get(key, []) if isinstance(item, str))
    return "\n".join(part for part in parts if isinstance(part, str))


def check_output(output: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(check_id: str, title: str, passed: bool, detail: str = "") -> None:
        checks.append({"id": check_id, "title": title, "passed": bool(passed), "detail": detail})

    summary = output.get("summary", "")
    topics = [item for item in output.get("topics", []) if isinstance(item, dict)]
    checks_body = [item for item in output.get("checks", []) if isinstance(item, str)]
    risks = [item for item in output.get("risks", []) if isinstance(item, str)]
    facts_signals = {item["signal_id"]: item for item in facts["signals"]}
    {item["topic_id"]: item for item in facts["topics"]}
    counts = facts["counts"]
    total = facts["total_score"]
    text = _all_text(output)

    # G1 structure
    record(
        "G1-1",
        "summary 长度 150-450",
        _length_ok(summary, *spec.LIMITS["summary"]),
        f"len={len(summary) if isinstance(summary, str) else 'n/a'}",
    )
    ids = [item.get("topic_id") for item in topics]
    shape_ok = (
        len(topics) == len(facts["topic_ids"])
        and all(tuple(sorted(item.keys())) == tuple(sorted(spec.TOPIC_KEYS)) for item in topics)
        and len(set(ids)) == len(ids)
    )
    record("G1-2", "议题条数与字段集", shape_ok, f"topics={len(topics)}")
    record(
        "G1-3",
        "ask 20-120 且以问号结尾",
        all(_length_ok(item.get("ask"), *spec.LIMITS["ask"]) for item in topics)
        and all(str(item.get("ask", "")).strip().endswith("？") for item in topics),
        f"topics={len(topics)}",
    )
    record(
        "G1-4",
        "verify 20-120",
        all(_length_ok(item.get("verify"), *spec.LIMITS["verify"]) for item in topics),
    )
    record(
        "G1-5",
        "watch_for 15-80",
        all(_length_ok(item.get("watch_for"), *spec.LIMITS["watch_for"]) for item in topics),
    )
    low, high, item_low, item_high = spec.LIMITS["checks"]
    r_low, r_high, r_item_low, r_item_high = spec.LIMITS["risks"]
    record(
        "G1-6",
        "checks / risks 条数与长度",
        low <= len(checks_body) <= high
        and all(item_low <= len(item.strip()) <= item_high for item in checks_body)
        and r_low <= len(risks) <= r_high
        and all(r_item_low <= len(item.strip()) <= r_item_high for item in risks),
    )

    # G2 coverage
    expected = list(facts["topic_ids"])
    missing = [item for item in expected if item not in ids]
    extra = [item for item in ids if item not in expected]
    record(
        "G2-1",
        "议题集合与程序严格相等",
        not missing and not extra and len(ids) == len(expected),
        f"missing={missing} extra={extra}",
    )
    signal_ok = True
    detail = ""
    for item in topics:
        refs = item.get("signal_ids")
        if not isinstance(refs, list) or not refs:
            signal_ok = False
            detail = f"{item.get('topic_id')} signal_ids empty"
            break
        bad = [
            ref
            for ref in refs
            if ref not in facts_signals
            or facts_signals[ref]["dimension"] != item.get("topic_id")
        ]
        if bad:
            signal_ok = False
            detail = f"{item.get('topic_id')} bad refs {bad}"
            break
    record("G2-2", "信号必须属于本议题维度", signal_ok, detail)
    referenced = {
        ref for item in topics for ref in item.get("signal_ids", []) if isinstance(ref, str)
    }
    uncovered = [
        item["signal_id"] for item in facts["signals"] if item["signal_id"] not in referenced
    ]
    record("G2-3", "每条信号都被本维度议题引用", not uncovered, f"uncovered={uncovered}")
    record(
        "G2-4",
        "summary 标明风险等级与人工核实",
        f"风险等级 {facts['risk_level']}" in summary and "人工核实" in summary,
    )

    # G3 numbers
    record("G3-1", "信号条数照抄", f"信号 {counts['signals']} 条" in summary)
    record("G3-2", "风险等级照抄", f"风险等级 {facts['risk_level']}" in summary)
    record("G3-3", "议题数照抄", f"议题 {counts['topics']} 项" in summary)
    record("G3-4", "总分照抄", f"总分 {total:.1f}" in summary)

    # G4 traceability
    unknown = sorted(ref for ref in referenced if ref not in facts_signals)
    record("G4-1", "引用的信号编号都存在", not unknown, f"unknown={unknown}")
    anchors_ok = True
    anchor_detail = ""
    for item in topics:
        reason = str(item.get("reason", ""))
        refs = [ref for ref in item.get("signal_ids", []) if isinstance(ref, str)]
        if not any(ref in reason for ref in refs):
            anchors_ok = False
            anchor_detail = f"{item.get('topic_id')} reason 无信号编号"
            break
        if any(ref not in reason for ref in refs):
            anchors_ok = False
            anchor_detail = f"{item.get('topic_id')} reason 漏引本议题信号"
            break
    record("G4-2", "reason 带本议题全部信号编号", anchors_ok, anchor_detail)

    # G5 executable
    action_ok = True
    action_detail = ""
    for item in topics:
        verify = str(item.get("verify", ""))
        if not any(word in verify for word in spec.VERIFY_ACTIONS):
            action_ok = False
            action_detail = f"{item.get('topic_id')} verify 无核实动作"
            break
    record("G5-1", "verify 含核实动作词", action_ok, action_detail)

    # G6 anchors
    record("G6-1", "summary 带需核实条数", f"需核实 {counts['verify_needed']} 项" in summary)
    record(
        "G6-2",
        "checks 带核实动作与数量",
        all("核实" in item and any(ch.isdigit() for ch in item) for item in checks_body),
    )

    # G7 forbidden
    hits = [phrase for phrase in spec.FORBIDDEN_PHRASES if phrase in text]
    record("G7-1", "不含自动化决策话术", not hits, f"hits={hits}")

    failed = [item["id"] for item in checks if not item["passed"]]
    return {
        "passed": not failed,
        "checks": checks,
        "checks_count": len(checks),
        "failed": failed,
    }
