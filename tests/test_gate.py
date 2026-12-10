"""Gate tests: baseline plus twenty targeted mutations."""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from retention_risk.domain.facts import build_facts
from retention_risk.domain.gate import check_output
from tests.fixture_model import valid_output

Mutator = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


def _topic(out: dict[str, Any], index: int = 0) -> dict[str, Any]:
    return out["topics"][index]


def _text(out: dict[str, Any]) -> str:
    parts = [out["summary"]]
    for item in out["topics"]:
        parts.extend([item["ask"], item["verify"], item["watch_for"], item["reason"]])
    parts.extend(out["checks"])
    parts.extend(out["risks"])
    return "\n".join(parts)


MUTATIONS: list[tuple[str, str, Mutator]] = [
    ("G1-1", "summary 过短", lambda out, f: {**out, "summary": "太短"}),
    (
        "G1-2",
        "议题条数不足",
        lambda out, f: {**out, "topics": out["topics"][:-1]},
    ),
    (
        "G1-3",
        "提问不以问号结尾",
        lambda out, f: {
            **out,
            "topics": [
                {**_topic(out), "ask": "这一块最近的具体情况是怎样的，能举一个例子说明吗"},
                *out["topics"][1:],
            ],
        },
    ),
    (
        "G1-4",
        "verify 过短",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "verify": "核对记录"}, *out["topics"][1:]],
        },
    ),
    (
        "G1-5",
        "watch_for 过短",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "watch_for": "观察"}, *out["topics"][1:]],
        },
    ),
    ("G1-6", "checks 只有一条", lambda out, f: {**out, "checks": ["核实 S01 的授权范围"]}),
    (
        "G2-1",
        "议题编号被改写",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "topic_id": "OTHER"}, *out["topics"][1:]],
        },
    ),
    (
        "G2-2",
        "引用其他维度信号",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "signal_ids": ["S02"]}, *out["topics"][1:]],
        },
    ),
    (
        "G2-3",
        "本维度信号漏引",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "signal_ids": ["S01"]}, *out["topics"][1:]],
        },
    ),
    (
        "G2-4",
        "summary 未写人工核实",
        lambda out, f: {**out, "summary": out["summary"].replace("人工核实", "看一下")},
    ),
    (
        "G3-1",
        "信号条数不符",
        lambda out, f: {**out, "summary": out["summary"].replace("信号 6 条", "信号 7 条")},
    ),
    (
        "G3-2",
        "风险等级不符",
        lambda out, f: {**out, "summary": out["summary"].replace("风险等级 中", "风险等级 高")},
    ),
    (
        "G3-3",
        "议题数不符",
        lambda out, f: {**out, "summary": out["summary"].replace("议题 5 项", "议题 4 项")},
    ),
    (
        "G3-4",
        "总分不符",
        lambda out, f: {**out, "summary": out["summary"].replace("总分 12.0", "总分 11.0")},
    ),
    (
        "G4-1",
        "引用不存在的信号",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "signal_ids": ["S99"]}, *out["topics"][1:]],
        },
    ),
    (
        "G4-2",
        "reason 未带信号编号",
        lambda out, f: {
            **out,
            "topics": [{**_topic(out), "reason": "该维度需要人工核实后再决定是否沟通。"},
                       *out["topics"][1:]],
        },
    ),
    (
        "G5-1",
        "verify 无核实动作",
        lambda out, f: {
            **out,
            "topics": [
                {**_topic(out), "verify": "查阅一下相关材料并了解情况再作判断说明"},
                *out["topics"][1:],
            ],
        },
    ),
    (
        "G6-1",
        "summary 未写需核实条数",
        lambda out, f: {**out, "summary": out["summary"].replace("需核实 5 项", "需核实若干项")},
    ),
    (
        "G6-2",
        "checks 无数量",
        lambda out, f: {
            **out,
            "checks": ["核实 S01 的授权", "核实 S02 的台账", "核实全部信号口径"],
        },
    ),
    (
        "G7-1",
        "出现调岗结论",
        lambda out, f: {**out, "risks": [*out["risks"], "建议调岗到支持岗观察一段时间"]},
    ),
]


@pytest.fixture
def facts(sample_case: dict) -> dict[str, Any]:
    return build_facts(sample_case)


@pytest.fixture
def baseline(facts: dict[str, Any]) -> dict[str, Any]:
    return valid_output(facts)


def test_baseline_passes(facts: dict[str, Any], baseline: dict[str, Any]) -> None:
    result = check_output(baseline, facts)
    assert result["passed"] is True
    assert result["checks_count"] == 20
    assert result["failed"] == []


def test_mutation_ids_are_unique() -> None:
    assert len({item[0] for item in MUTATIONS}) == 20


@pytest.mark.parametrize(("expected", "label", "mutate"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_mutation_is_caught(
    facts: dict[str, Any],
    baseline: dict[str, Any],
    expected: str,
    label: str,
    mutate: Mutator,
) -> None:
    mutated = mutate(copy.deepcopy(baseline), facts)
    result = check_output(mutated, facts)
    assert result["passed"] is False, label
    assert expected in result["failed"], label
