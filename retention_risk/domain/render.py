"""Markdown rendering for the retention-risk review plan."""
from __future__ import annotations

from typing import Any


def _signal_table(facts: dict[str, Any]) -> list[str]:
    rows = [
        "| 信号 | 维度 | 指标 | 取值 | 采集日 | 强度 | 授权 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in facts["signals"]:
        rows.append(
            f"| {item['signal_id']} | {item['dimension_label']} | {item['label']} "
            f"| {item['value']:g} {item['unit']} | {item['as_of']} "
            f"| {item['band_label']} | {'是' if item['authorized'] else '待补'} |"
        )
    return rows


def _dimension_table(facts: dict[str, Any]) -> list[str]:
    rows = [
        "| 维度 | 权重 | 维度分 | 强度 | 涉及信号 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in facts["dimensions"]:
        rows.append(
            f"| {item['dimension_label']} | {item['weight']} | {item['score']} "
            f"| {item['band_label']} | {'/'.join(item['signal_ids'])} |"
        )
    rows.append(f"| **合计** | - | **{facts['total_score']}** | {facts['risk_level']} | - |")
    return rows


def _provenance(meta: dict[str, Any] | None) -> list[str]:
    if not meta:
        return []
    lines = ["## 0. 版本与来源", ""]
    lines.append(f"- 阶段：{meta.get('stage', 'unknown')}")
    lines.append(f"- 是否人工编辑：{'是' if meta.get('edited') else '否'}")
    for label, key in (
        ("原模型稿", "original_output_sha256"),
        ("模型稿", "model_output_sha256"),
        ("计划", "plan_sha256"),
        ("成稿", "final_sha256"),
    ):
        value = meta.get(key)
        if value:
            lines.append(f"- {label}摘要：`{value}`")
    lines.append("")
    log = meta.get("edit_log") or []
    if log:
        lines.extend(["### 人工编辑记录", ""])
        for index, item in enumerate(log, start=1):
            fields = "/".join(item.get("fields", []))
            lines.append(
                f"- 第 {index} 次（{item.get('at', '')}）：{fields}；"
                f"前稿 `{item.get('before_sha256', '')[:16]}` → "
                f"后稿 `{item.get('after_sha256', '')[:16]}`"
            )
        lines.append("")
    return lines


def render_markdown(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    employee = facts["employee"]
    counts = facts["counts"]
    lines.append(f"# {case['title']} · 留任沟通复核计划")
    lines.append("")
    lines.append(f"- 复核编号：{case.get('review_id', '未分配')}")
    lines.append(f"- 数据基准日：{facts['as_of']}")
    lines.append(
        f"- 员工：{employee['employee_id']} / {employee['role']} / {employee['level']} "
        f"/ 入职 {employee['hire_date']} / 现岗 {employee['months_in_role']} 个月"
    )
    lines.append(
        f"- 输入信号 {counts['signals']} 条"
        f"（已授权 {counts['signals_authorized']} 条 / 待补授权 {counts['signals_pending']} 条），"
        f"议题 {counts['topics']} 项，结论档位：{facts['stance']['label']}"
    )
    lines.append("")
    lines.extend(_provenance(meta))
    lines.append("## 1. 员工与输入信号概览")
    lines.append("")
    lines.extend(_signal_table(facts))
    lines.append("")
    if facts["context_notes"]:
        for note in facts["context_notes"]:
            lines.append(f"- {note['note_id']}：{note['text']}")
    else:
        lines.append("- 未提供用户授权背景记录。")
    lines.append("")
    lines.append("## 2. 规则打分与风险等级")
    lines.append("")
    lines.extend(_dimension_table(facts))
    lines.append("")
    lines.append(
        f"程序按各维度内置分档规则取最高档并乘以权重求和，总分 {facts['total_score']}，"
        f"风险等级 {facts['risk_level']}；等级只表示需人工核实的优先级，不构成对个人去留的判断。"
    )
    lines.append("")
    lines.append("## 3. 需人工核实的议题（程序给定）")
    lines.append("")
    for item in facts["topics"]:
        lines.append(
            f"- `{item['topic_id']}` {item['dimension_label']}：{item['score']} 分"
            f"（{item['band_label']}），信号 {'/'.join(item['signal_ids'])}"
        )
    lines.append("")
    lines.append("## 4. 留任沟通复核计划")
    lines.append("")
    lines.append(output["summary"])
    lines.append("")
    for index, item in enumerate(output["topics"], start=1):
        lines.append(f"### 议题 {index} · {item['topic_id']}")
        lines.append("")
        lines.append(f"- 沟通提问：{item['ask']}")
        lines.append(f"- 核实动作：{item['verify']}")
        lines.append(f"- 观察信号：{item['watch_for']}")
        lines.append(f"- 依据：{item['reason']}")
        lines.append("")
    lines.append("## 5. 沟通前核实动作与时间安排")
    lines.append("")
    for item in output["checks"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## 6. 误判与合规提示")
    lines.append("")
    for item in output["risks"]:
        lines.append(f"- {item}")
    lines.append("")
    if facts["problems"]:
        lines.append("程序提示：")
        lines.append("")
        for item in facts["problems"]:
            lines.append(f"- [{item['severity']}] {item['code']}：{item['reason']}")
        lines.append("")
    lines.append("## 7. 复核记录")
    lines.append("")
    lines.append("- 本计划需由直属管理者与 HR 共同复核后，方可作为沟通准备材料使用。")
    lines.append("- 任何议题结论须回到原始记录核实；不得以本计划直接作出人事决定。")
    lines.append("")
    lines.append("## 8. 来源与摘要")
    lines.append("")
    for source in case["sources"]:
        lines.append(f"- {source['name']}（版本 {source['version']}）")
    lines.append("")
    lines.append("程序摘要：")
    lines.append("")
    lines.append(
        f"输入信号 {counts['signals']} 条"
        f"（已授权 {counts['signals_authorized']} 条 / 待补授权 {counts['signals_pending']} 条）；"
        f"风险等级 {facts['risk_level']}；"
        f"总分 {facts['total_score']}；议题 {counts['topics']} 项；"
        f"阻断 {counts['blocking']} 条 / 提醒 {counts['reminders']} 条。"
    )
    lines.append("")
    return "\n".join(lines)