"""Rendering consistency tests for signal authorization counts."""
from __future__ import annotations

import copy

from retention_risk.domain.facts import build_facts
from retention_risk.domain.render import render_markdown
from tests.fixture_model import valid_output


def test_mixed_authorization_counts_match_table_and_stance(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    markdown = render_markdown(sample_case, facts, valid_output(facts))
    assert facts["counts"]["signals_authorized"] == 5
    assert facts["counts"]["signals_pending"] == 1
    assert (
        "- 输入信号 6 条（已授权 5 条 / 待补授权 1 条），议题 5 项，"
        "结论档位：先补授权再沟通" in markdown
    )
    assert "## 1. 员工与输入信号概览" in markdown
    assert (
        "| S02 | 绩效与产出 | 目标完成率环比下降 | 12 个百分点 | 2026-09-30 | 明显 | 待补 |"
        in markdown
    )
    assert "输入信号 6 条（已授权 5 条 / 待补授权 1 条）；风险等级 中" in markdown
    assert "授权信号 6 条" not in markdown
    assert "员工与授权信号概览" not in markdown


def test_all_authorized_counts_show_zero_pending(sample_case: dict) -> None:
    case = copy.deepcopy(sample_case)
    for signal in case["facts"]["signals"]:
        if "授权" not in signal["origin"]:
            signal["origin"] += "（用户授权）"
    facts = build_facts(case)
    markdown = render_markdown(case, facts, valid_output(facts))
    assert facts["counts"]["signals_authorized"] == 6
    assert facts["counts"]["signals_pending"] == 0
    assert (
        "- 输入信号 6 条（已授权 6 条 / 待补授权 0 条），议题 5 项，"
        "结论档位：安排复核沟通" in markdown
    )
    assert "输入信号 6 条（已授权 6 条 / 待补授权 0 条）；风险等级 中" in markdown
    assert "| 待补 |" not in markdown
    assert "| 是 |" in markdown
    assert "授权信号 6 条" not in markdown
    assert "员工与授权信号概览" not in markdown