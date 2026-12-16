"""Facts-layer tests for retention_risk."""
from __future__ import annotations

import copy

import pytest

from retention_risk.domain.facts import FactsError, build_facts


def test_counts_and_total(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    assert facts["counts"] == {
        "signals": 6,
        "signals_authorized": 5,
        "signals_pending": 1,
        "dimensions_with_score": 5,
        "topics": 5,
        "problems": 4,
        "blocking": 1,
        "reminders": 3,
        "verify_needed": 5,
    }
    assert facts["total_score"] == 12.0
    assert facts["risk_level"] == "中"
    assert facts["stance"]["key"] == "blocked"


def test_topics_follow_dimension_order(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    assert facts["topic_ids"] == [
        "ATTENDANCE",
        "PERFORMANCE",
        "ENGAGEMENT",
        "COMPENSATION",
        "CAREER",
    ]
    for topic in facts["topics"]:
        assert topic["signal_ids"]
        assert topic["topic_id"] in topic["reason"]


def test_dimension_scores(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    scores = {item["dimension"]: item["score"] for item in facts["dimensions"]}
    assert scores == {
        "ATTENDANCE": 2.0,
        "PERFORMANCE": 2.4,
        "ENGAGEMENT": 3.0,
        "COMPENSATION": 2.2,
        "CAREER": 2.4,
    }


def test_signal_bands(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    bands = {item["signal_id"]: item["band"] for item in facts["signals"]}
    assert bands == {"S01": 2, "S02": 2, "S03": 3, "S04": 2, "S05": 3, "S06": 1}
    assert "S02" in facts["verify_needed"]
    assert "S06" not in facts["verify_needed"]


def test_problem_codes(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    codes = [(item["code"], item["signal_id"]) for item in facts["problems"]]
    assert ("B-ORIGIN", "S02") in codes
    assert ("R-STALE", "S05") in codes
    assert ("R-SPARSE", "S03") in codes


def test_stale_age(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    row = next(item for item in facts["signals"] if item["signal_id"] == "S05")
    assert row["age_days"] > 90
    assert row["authorized"] is True
    s02 = next(item for item in facts["signals"] if item["signal_id"] == "S02")
    assert s02["authorized"] is False


def test_missing_context_notes_adds_reminder(sample_case: dict) -> None:
    sample_case["facts"].pop("context_notes")
    facts = build_facts(sample_case)
    assert any(item["code"] == "R-NO-CONTEXT" for item in facts["problems"])


def test_low_risk_stance(sample_case: dict) -> None:
    sample_case["facts"]["signals"] = [
        {
            "signal_id": "S01",
            "dimension": "ATTENDANCE",
            "label": "近 3 月迟到次数",
            "value": 1,
            "unit": "次",
            "as_of": "2026-11-30",
            "origin": "考勤系统导出（用户授权）",
        }
    ]
    facts = build_facts(sample_case)
    assert facts["total_score"] == 0.0
    assert facts["risk_level"] == "低"
    assert facts["topics"] == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c["facts"].pop("signals"),
        lambda c: c["facts"].update(signals=[]),
        lambda c: c["facts"].update(as_of="2026-13-01"),
        lambda c: c["facts"]["signals"][0].update(as_of="2030-01-01"),
        lambda c: c["facts"]["signals"][0].update(dimension="MAGIC"),
        lambda c: c["facts"]["signals"][1].update(signal_id="S01"),
        lambda c: c["facts"]["signals"][0].update(value=-3),
        lambda c: c["facts"]["signals"][0].update(origin=" "),
        lambda c: c["facts"].pop("employee"),
    ],
)
def test_invalid_inputs(sample_case: dict, mutate) -> None:
    case = copy.deepcopy(sample_case)
    mutate(case)
    with pytest.raises(FactsError):
        build_facts(case)
