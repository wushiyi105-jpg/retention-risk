"""Model-driven tool-or-final planning for retention-risk."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from retention_risk.domain.gate import check_output
from retention_risk.domain.tools import (
    TOOL_STEP_LIMIT,
    TOOL_VERSION,
    ToolError,
    ToolNotFoundError,
    ToolRegistry,
)

ActionCallback = Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]]


class PlanError(ValueError):
    """The plan violates the tool-or-final protocol."""


class PlanStepLimitError(PlanError):
    """The planner exceeded the allowed number of decisions."""


def _digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _step_record(
    index: int,
    action: str,
    payload: dict[str, Any],
    *,
    ok: bool,
    observation: dict[str, Any] | None = None,
    error: str = "",
    observation_sha256: str = "",
) -> dict[str, Any]:
    return {
        "step": index,
        "action": action,
        "tool": payload.get("tool"),
        "args": payload.get("args", {}),
        "reason": payload.get("reason", ""),
        "ok": ok,
        "output": payload.get("output") if action == "final" else None,
        "observation": observation,
        "observation_sha256": observation_sha256,
        "error": error,
    }


def _decision(step: Any, index: int) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise PlanError(f"step {index} must be an object")
    action = step.get("action")
    if action not in {"tool", "final"}:
        raise PlanError(f"step {index} action must be tool or final")
    if action == "tool":
        expected = {"action", "tool", "args", "reason"}
        if "args" not in step:
            step = {**step, "args": {}}
    else:
        expected = {"action", "output", "reason"}
    extra = [key for key in step if key not in expected]
    missing = [key for key in expected if key not in step]
    if missing or extra:
        raise PlanError(f"step {index} {action} keys must be exactly {sorted(expected)}")
    if not isinstance(step["reason"], str) or not step["reason"].strip():
        raise PlanError(f"step {index} reason must be a non-empty string")
    if action == "tool" and not isinstance(step["args"], dict):
        raise PlanError(f"step {index} args must be an object")
    return step


def validate_output(facts: dict[str, Any], output: Any) -> dict[str, Any]:
    if not isinstance(output, dict):
        raise PlanError("final output must be an object")
    report = check_output(output, facts)
    if not report["passed"]:
        failed = [
            f"{item['id']} {item['title']}: {item['detail']}".strip()
            for item in report["checks"]
            if not item["passed"]
        ]
        raise PlanError("门禁未通过：" + "；".join(failed))
    return output


def run_agent_plan(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    decide: ActionCallback,
    *,
    max_steps: int = TOOL_STEP_LIMIT,
    max_rejections: int = 4,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    registry = ToolRegistry(facts, source_refs)
    trace: list[dict[str, Any]] = []
    tool_calls = 0
    feedback = ""
    rejections = 0
    last_rejection = ""
    for index in range(1, max_steps + 1):
        try:
            step = decide(
                {
                    "step": index,
                    "tools": registry.describe(),
                    "trace": trace,
                    "feedback": feedback,
                },
                trace,
            )
        except PlanStepLimitError:
            raise
        except Exception as exc:
            raise PlanError(f"model decision failed at step {index}: {exc}") from exc
        try:
            if isinstance(step, dict) and step.get("action") == "invalid":
                detail = str(step.get("reason") or "").strip()
                raise PlanError(detail or f"step {index} decision is invalid")
            step = _decision(step, index)
        except PlanError as exc:
            last_rejection = str(exc)
            rejections += 1
            if rejections > max_rejections:
                raise
            feedback = (
                f"上一轮决策未被接受：{exc}。"
                "只输出一个 JSON 对象，严格使用 action/tool/args/reason 或 "
                "action/output/reason 键。"
            )
            continue
        if step["action"] == "tool":
            try:
                result = registry.call(step["tool"], step["args"])
            except ToolNotFoundError as exc:
                trace.append(_step_record(len(trace) + 1, "tool", step, ok=False, error=str(exc)))
                raise PlanError(str(exc)) from exc
            except ToolError as exc:
                error = f"{type(exc).__name__}: {exc}"
                trace.append(_step_record(len(trace) + 1, "tool", step, ok=False, error=error))
                feedback = f"工具调用失败：{error}。请修正参数或改用其他工具读取。"
                continue
            tool_calls += 1
            trace.append(
                _step_record(
                    len(trace) + 1,
                    "tool",
                    step,
                    ok=True,
                    observation=result["observation"],
                    observation_sha256=result["observation_sha256"],
                )
            )
            feedback = ""
            continue
        if tool_calls == 0:
            last_rejection = "final before any successful tool call"
            rejections += 1
            if rejections > max_rejections:
                raise PlanError("final before any successful tool call")
            feedback = (
                "上一轮直接给终稿但还没有成功调用任何只读工具；"
                "请先调用工具读取信号与问题证据，再提交终稿。"
            )
            continue
        distinct = {
            item["tool"]
            for item in trace
            if item.get("action") == "tool" and item.get("ok")
        }
        if len(distinct) < 2:
            last_rejection = "final requires observations from two distinct tools"
            rejections += 1
            if rejections > max_rejections:
                raise PlanError("final requires observations from two distinct tools")
            feedback = (
                "上一轮终稿前只成功调用了一个工具；"
                "终稿前至少需要成功调用两个不同工具读取证据。"
            )
            continue
        try:
            checked = validate_output(facts, step["output"])
        except PlanError as exc:
            last_rejection = str(exc)
            rejections += 1
            if rejections > max_rejections:
                raise
            feedback = (
                f"上一轮终稿未被接受：{exc}。"
                "请对照硬规则逐项修正后重新提交终稿，只输出一个 JSON 决策对象；"
                "终稿仍须使用 action/output/reason 包裹。"
            )
            continue
        trace.append(_step_record(len(trace) + 1, "final", step, ok=True))
        return checked, trace
    detail = f"；最后拒绝原因：{last_rejection}" if last_rejection else ""
    raise PlanStepLimitError(f"plan exceeded {max_steps} steps without final{detail}")


def replay_tools(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    trace: list[dict[str, Any]],
) -> None:
    """Recompute every successful observation and compare content and digest."""
    registry = ToolRegistry(facts, source_refs)
    for item in trace:
        if not isinstance(item, dict) or item.get("action") != "tool" or item.get("ok") is not True:
            continue
        result = registry.call(item.get("tool"), item.get("args"))
        if result["observation_sha256"] != item.get("observation_sha256"):
            raise PlanError(f"tool observation digest mismatch at step {item.get('step')}")
        if result["observation"] != item.get("observation"):
            raise PlanError(f"tool observation content mismatch at step {item.get('step')}")


def _trace_keys() -> set[str]:
    return {
        "step",
        "action",
        "tool",
        "args",
        "reason",
        "ok",
        "output",
        "observation",
        "observation_sha256",
        "error",
    }


def validate_plan(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    plan: Any,
    original_output: dict[str, Any],
    model_output: dict[str, Any],
) -> None:
    """Validate the whole trace and bind its unique final step to the model draft."""
    if not isinstance(plan, dict):
        raise PlanError("agent plan must be an object")
    expected_plan_keys = {
        "tool_version",
        "step_limit",
        "trace",
        "summary",
        "explanation",
        "http_requests",
    }
    if set(plan) != expected_plan_keys:
        raise PlanError(
            "agent plan keys must be exactly "
            + str(sorted(expected_plan_keys))
        )
    if plan["tool_version"] != TOOL_VERSION:
        raise PlanError("agent plan tool_version mismatch")
    if plan["step_limit"] != TOOL_STEP_LIMIT:
        raise PlanError("agent plan step_limit mismatch")
    if not isinstance(plan["http_requests"], int) or plan["http_requests"] < 0:
        raise PlanError("agent plan http_requests must be a non-negative integer")
    trace = plan["trace"]
    if not isinstance(trace, list) or not 1 <= len(trace) <= TOOL_STEP_LIMIT:
        raise PlanError("agent plan trace must be a non-empty bounded array")
    final_count = 0
    successful_tools: list[str] = []
    registry = ToolRegistry(facts, source_refs)
    for expected_step, item in enumerate(trace, start=1):
        if not isinstance(item, dict) or set(item) != _trace_keys():
            raise PlanError(f"trace step {expected_step} keys are invalid")
        if item["step"] != expected_step:
            raise PlanError("trace steps must be consecutive from 1")
        action = item["action"]
        if action not in {"tool", "final"}:
            raise PlanError(f"trace step {expected_step} has invalid action")
        if not isinstance(item["reason"], str) or not item["reason"].strip():
            raise PlanError(f"trace step {expected_step} reason is empty")
        if action == "tool":
            if item["tool"] is None or not isinstance(item["args"], dict):
                raise PlanError(f"trace step {expected_step} tool payload is invalid")
            if item["output"] is not None:
                raise PlanError(f"tool step {expected_step} must not carry output")
            if item["ok"]:
                try:
                    result = registry.call(item["tool"], item["args"])
                except ToolError as exc:
                    raise PlanError(
                        f"successful tool step {expected_step} no longer replays: {exc}"
                    ) from exc
                if result["observation"] != item["observation"]:
                    raise PlanError(f"tool observation content mismatch at step {expected_step}")
                if result["observation_sha256"] != item["observation_sha256"]:
                    raise PlanError(f"tool observation digest mismatch at step {expected_step}")
                if not item["observation_sha256"]:
                    raise PlanError(f"tool step {expected_step} lacks observation digest")
                successful_tools.append(item["tool"])
            else:
                if item["observation"] is not None or item["observation_sha256"]:
                    raise PlanError(f"failed tool step {expected_step} carries observation")
                if not item["error"] or ":" not in item["error"]:
                    raise PlanError(f"failed tool step {expected_step} lacks typed error")
                try:
                    registry.call(item["tool"], item["args"])
                except ToolError as exc:
                    expected_error = f"{type(exc).__name__}: {exc}"
                    if item["error"] != expected_error:
                        raise PlanError(
                            f"failed tool step {expected_step} error mismatch"
                        ) from exc
                else:
                    raise PlanError(f"failed tool step {expected_step} unexpectedly succeeds")
            continue
        final_count += 1
        if expected_step != len(trace):
            raise PlanError("final step must be the unique last step")
        if not item["ok"]:
            raise PlanError("final step must be successful")
        if item["tool"] is not None or item["args"]:
            raise PlanError("final step must not carry tool arguments")
        if item["observation"] is not None or item["observation_sha256"]:
            raise PlanError("final step must not carry tool observation")
        if item["error"]:
            raise PlanError("successful final step must not carry error")
        if item["output"] != original_output:
            raise PlanError("final output is not the original model draft")
        if item["output"] != model_output:
            raise PlanError("final output is not the stored model output")
    if final_count != 1:
        raise PlanError("agent plan must contain exactly one final step")
    if len(set(successful_tools)) < 2:
        raise PlanError("agent plan must contain two distinct successful tools")
    expected_summary = plan_summary(trace)
    if plan["summary"] != expected_summary:
        raise PlanError("agent plan summary does not match the trace")
    if plan["explanation"] != explain_trace(trace):
        raise PlanError("agent plan explanation does not match the trace")
    if _digest(original_output) != _digest(model_output):
        raise PlanError("original and stored model outputs differ")


def plan_summary(trace: list[dict[str, Any]]) -> dict[str, Any]:
    tools = [item["tool"] for item in trace if item.get("action") == "tool" and item.get("ok")]
    return {
        "tool_version": TOOL_VERSION,
        "step_limit": TOOL_STEP_LIMIT,
        "step_count": len(trace),
        "tool_calls": len(tools),
        "tools": tools,
    }


def explain_trace(trace: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in trace:
        if item.get("action") == "tool":
            status = "成功" if item.get("ok") else "失败"
            lines.append(
                f"第 {item['step']} 步：查 {item['tool']}（{status}）；"
                f"原因：{item.get('reason', '')}"
            )
        else:
            lines.append(f"第 {item['step']} 步：给出留任沟通与核实结论")
    return "\n".join(lines)


def dump_trace(trace: list[dict[str, Any]]) -> str:
    return json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(",", ":"))