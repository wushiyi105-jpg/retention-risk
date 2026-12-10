"""Deterministic, gate-passing model output derived from program facts."""
from __future__ import annotations

from typing import Any


def valid_output(facts: dict[str, Any]) -> dict[str, Any]:
    counts = facts["counts"]
    signals = {item["signal_id"]: item for item in facts["signals"]}
    summary = (
        f"本次共整理信号 {counts['signals']} 条用户授权记录，风险等级 {facts['risk_level']}，"
        f"总分 {facts['total_score']:.1f}。程序按考勤、绩效、投入、薪酬、发展五个维度的分档规则"
        f"裁出议题 {counts['topics']} 项，其中需核实 {counts['verify_needed']} 项，"
        f"阻断 {counts['blocking']} 条，S02 的绩效数据来源未见授权标记。"
        "下列议题只用于沟通准备，任何结论都须人工核实原始记录后形成，不构成对员工去留的判断，"
        "也不能替代管理者与 HR 的正式复核。"
    )
    topics: list[dict[str, Any]] = []
    for item in facts["topics"]:
        ids = list(item["signal_ids"])
        first = signals[ids[0]]
        topics.append(
            {
                "topic_id": item["topic_id"],
                "ask": f"{first['label']}这一块最近的具体情况是怎样的，能举一个最近的例子说明吗？",
                "verify": f"核对 {'/'.join(ids)} 的原始记录，向直属主管确认统计口径与时间范围",
                "watch_for": f"观察员工谈到 {'/'.join(ids)} 时是否回避细节或与记录不一致",
                "signal_ids": ids,
                "reason": (
                    f"议题 {item['topic_id']} 依据信号 {'/'.join(ids)}，"
                    f"程序给出 {item['score']} 分（{item['band_label']}），需人工核实后再沟通。"
                ),
            }
        )
    return {
        "summary": summary,
        "topics": topics,
        "checks": [
            f"沟通前 2 个工作日核实 {facts['signals'][0]['signal_id']} 的授权范围与导出时间",
            f"核实 {facts['signals'][1]['signal_id']} 的原始台账编号，并对照 3 个月内的记录",
            f"核实全部 {counts['signals']} 条信号的采集口径，形成 1 页核对记录",
        ],
        "risks": [
            "阻断项 S02 的绩效来源未见授权标记，补授权前不得在沟通中引用该数据",
            "单一显著信号（S03、S05）易放大误判，需结合面谈与历史记录交叉核实",
            "本计划不构成离职预测，任何人事动作须另行走正式流程并留存书面记录",
        ],
    }
