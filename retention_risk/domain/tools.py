"""Read-only evidence tools for retention-risk."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

TOOL_VERSION = "1.1"
TOOL_STEP_LIMIT = 16

TOOL_ARG_SCHEMAS: dict[str, dict[str, str]] = {
    "retention_overview": {},
    "employee_detail": {},
    "signal_detail": {"signal_id": "S01"},
    "dimension_detail": {"dimension": "ATTENDANCE"},
    "topic_detail": {"topic_id": "ATTENDANCE"},
    "problem_detail": {},
    "source_lookup": {"source_id": "S1 或 NOTES"},
}


class ToolError(ValueError):
    """Unknown tool, bad arguments or unavailable object."""


class ToolNotFoundError(ToolError):
    """The requested tool is not registered."""


class ToolArgumentError(ToolError):
    """Arguments do not match the tool contract."""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _only(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    """Deterministic read-only view over retention facts."""

    def __init__(self, facts: dict[str, Any], source_refs: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.source_refs = source_refs
        self._signals = {row["signal_id"]: row for row in facts["signals"]}
        self._dimensions = {row["dimension"]: row for row in facts["dimensions"]}
        self._topics = {row["topic_id"]: row for row in facts["topics"]}
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "retention_overview": (
                "总览：员工、信号/议题/风险计数、总分、风险等级与结论",
                self._retention_overview,
            ),
            "employee_detail": (
                "读取员工岗位、职级、入职日期与在岗月数",
                self._employee_detail,
            ),
            "signal_detail": (
                "按信号编号读取维度、标签、数值、来源、日期、授权与分档",
                self._signal_detail,
            ),
            "dimension_detail": (
                "按维度读取权重、得分、分档与全部信号编号",
                self._dimension_detail,
            ),
            "topic_detail": (
                "按议题编号读取维度、得分、分档、原因与信号编号",
                self._topic_detail,
            ),
            "problem_detail": (
                "读取全部问题码、级别、归属信号与原因",
                self._problem_detail,
            ),
            "source_lookup": (
                "按 S 序号读取来源名称与版本，或读取授权背景记录",
                self._source_lookup,
            ),
        }

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "description": desc,
                "args_schema": TOOL_ARG_SCHEMAS.get(name, {}),
            }
            for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _retention_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        facts = self.facts
        return {
            "as_of": facts["as_of"],
            "employee": dict(facts["employee"]),
            "counts": facts["counts"],
            "total_score": facts["total_score"],
            "risk_level": facts["risk_level"],
            "stance": facts["stance"],
            "topic_ids": list(facts["topic_ids"]),
            "problem_codes": [row["code"] for row in facts["problems"]],
        }

    def _employee_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        return dict(self.facts["employee"])

    def _signal_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        signal_id = _require_str(args, "signal_id")
        _only(args, ("signal_id",))
        row = self._signals.get(signal_id)
        if row is None:
            raise ToolArgumentError(f"unknown signal_id: {signal_id}")
        return dict(row)

    def _dimension_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        dimension = _require_str(args, "dimension")
        _only(args, ("dimension",))
        row = self._dimensions.get(dimension)
        if row is None:
            raise ToolArgumentError(f"unknown dimension: {dimension}")
        return dict(row)

    def _topic_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        topic_id = _require_str(args, "topic_id")
        _only(args, ("topic_id",))
        row = self._topics.get(topic_id)
        if row is None:
            raise ToolArgumentError(f"unknown topic_id: {topic_id}")
        return dict(row)

    def _problem_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        return {
            "problems": [dict(row) for row in self.facts["problems"]],
            "verify_needed": list(self.facts["verify_needed"]),
        }

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        source_id = _require_str(args, "source_id")
        _only(args, ("source_id",))
        if source_id == "NOTES":
            return {
                "source_id": "NOTES",
                "notes": [dict(row) for row in self.facts["context_notes"]],
            }
        if not source_id.startswith("S") or not source_id[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1 or NOTES")
        position = int(source_id[1:]) - 1
        if position < 0 or position >= len(self.source_refs):
            raise ToolArgumentError(f"unknown source: {source_id}")
        return {"source_id": source_id, **self.source_refs[position]}
