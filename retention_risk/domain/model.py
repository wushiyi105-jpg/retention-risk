"""Runtime model client for the retention-risk review plan."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from retention_risk.domain import spec

SYSTEM_PROMPT = """你是离职预警场景的沟通准备助手：把程序算好的「需核实议题」写成留任沟通复核计划。

硬规则：
1. topics 的 topic_id 必须与输入的 topic_ids 完全一致，不得增加、删除、改名或合并；
   每个 topic 只能包含 topic_id、ask、verify、watch_for、signal_ids、reason 六个键。
2. summary 150-450 字，必须原样包含「信号 N 条」「风险等级 X」「总分 S」「议题 T 项」
   「需核实 K 项」，并包含「人工核实」四个字；数字照抄输入，总分保留一位小数（如 12.0）。
3. 每个 topic 的 ask 20-120 字，以全角问号「？」结尾，只问该议题对应维度，不得跨维度提问。
4. 每个 topic 的 signal_ids 必须照抄该议题给出的 signal_ids，不得引用其他议题的信号，也不得遗漏。
5. verify 20-120 字，写清要核实什么、找谁核实、核对哪份记录，必须包含「核对」「确认」
   「复核」「问清」「查看」「调阅」「约谈」「对照」「记录」之一。
6. watch_for 15-80 字，写沟通中要观察的具体信号。
7. reason 必须逐个写出该议题全部 signal_ids 的编号，并引用程序给出的分值与等级。
8. checks 2-4 条，每条 15-80 字，必须同时包含「核实」二字和至少一个阿拉伯数字；
   risks 2-3 条，每条 20-100 字；checks 是沟通前的准备动作，risks 是误判与合规风险；
   不得给出任何对员工的结论性评价。
9. 禁止出现：建议辞退、建议劝退、直接开除、预判离职、必然离职、一定会走、
   绩效不合格结论、建议降薪、建议调岗、自动化决策。
10. 你只提出需要人工核实与沟通的议题，不做离职预测，不替代管理者做人事决定。"""

OUTPUT_SCHEMA = {
    "summary": "string",
    "topics": [
        {
            "topic_id": "string",
            "ask": "string",
            "verify": "string",
            "watch_for": "string",
            "signal_ids": ["string"],
            "reason": "string",
        }
    ],
    "checks": ["string"],
    "risks": ["string"],
}


class ModelConfigError(RuntimeError):
    """Raised when runtime model configuration is missing."""


class ModelTimeout(RuntimeError):
    """Raised when the model call times out."""


class ModelHTTPError(RuntimeError):
    """Raised when the model endpoint returns a non-2xx response."""


class ModelOutputError(RuntimeError):
    """Raised when the model output cannot be parsed as the expected envelope."""


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float = 60.0


def resolve_config() -> ModelConfig:
    """Resolve the effective per-field configuration on every call."""
    from retention_risk.domain.ai_settings import effective_config

    return effective_config()


class HttpTransport:
    """Single-shot JSON POST to an OpenAI-compatible chat endpoint."""

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.requests_made = 0

    def post(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        payload = json.dumps(
            {"model": self.config.model, "messages": messages, "temperature": 0.2},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key.strip():
            headers["Authorization"] = f"Bearer {self.config.api_key.strip()}"
        request = urllib.request.Request(
            self.config.base_url.rstrip("/") + "/chat/completions",
            data=payload,
            headers=headers,
            method="POST",
        )
        self.requests_made += 1
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
                body = response.read().decode("utf-8")
        except TimeoutError as exc:
            raise ModelTimeout("model call timed out") from exc
        except urllib.error.HTTPError as exc:
            raise ModelHTTPError(f"model endpoint returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ModelHTTPError(f"model endpoint unreachable: {exc.reason}") from exc
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise ModelOutputError("model response is not JSON") from exc


def probe_model(config: ModelConfig | None = None) -> dict[str, Any]:
    """Single tiny call used by BYOK settings to verify connectivity."""
    config = config or resolve_config()
    transport = HttpTransport(config)
    started = time.monotonic()
    response = transport.post([{"role": "user", "content": "ping"}])
    elapsed = round((time.monotonic() - started) * 1000, 1)
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelOutputError("probe response has no choices")
    return {
        "status": "ok",
        "model": config.model,
        "http_requests": transport.requests_made,
        "latency_ms": elapsed,
    }


def build_messages(facts: dict[str, Any]) -> list[dict[str, str]]:
    payload = {
        "as_of": facts["as_of"],
        "employee": facts["employee"],
        "signals": [
            {
                "signal_id": item["signal_id"],
                "dimension": item["dimension"],
                "dimension_label": item["dimension_label"],
                "label": item["label"],
                "value": item["value"],
                "unit": item["unit"],
                "as_of": item["as_of"],
                "age_days": item["age_days"],
                "band": item["band"],
                "band_label": item["band_label"],
                "authorized": item["authorized"],
            }
            for item in facts["signals"]
        ],
        "dimensions": facts["dimensions"],
        "context_notes": facts["context_notes"],
        "total_score": facts["total_score"],
        "risk_level": facts["risk_level"],
        "topic_ids": facts["topic_ids"],
        "topics": facts["topics"],
        "verify_needed": facts["verify_needed"],
        "problems": facts["problems"],
        "stance": facts["stance"],
        "counts": facts["counts"],
        "output_schema": OUTPUT_SCHEMA,
    }
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                "下面是程序算好的事实与必须覆盖的议题，请只输出 JSON 对象，不要输出其他文字：\n"
                + json.dumps(payload, ensure_ascii=False, indent=2)
            ),
        },
    ]


def build_agent_messages(facts: dict[str, Any]) -> list[dict[str, str]]:
    """Build the minimal initial context for the evidence-first agent mode.

    Only hard program facts, the topic targets and the output schema are given.
    Signal details, problem codes, context notes and source rows are withheld on
    purpose so the model has to fetch them through the read-only tools.
    """
    payload = {
        "as_of": facts["as_of"],
        "employee": {
            "employee_id": facts["employee"]["employee_id"],
            "role": facts["employee"]["role"],
            "level": facts["employee"]["level"],
        },
        "counts": facts["counts"],
        "total_score": facts["total_score"],
        "risk_level": facts["risk_level"],
        "stance": facts["stance"],
        "topic_ids": facts["topic_ids"],
        "topics": [
            {
                "topic_id": item["topic_id"],
                "dimension_label": item["dimension_label"],
                "score": item["score"],
                "band_label": item["band_label"],
                "signal_ids": item["signal_ids"],
            }
            for item in facts["topics"]
        ],
        "output_schema": OUTPUT_SCHEMA,
    }
    user = (
        "这是 agent 取证模式。初始上下文只提供程序硬事实、议题目标（topic_id 与 signal_ids）"
        "和输出结构，不提供信号明细（标签、数值、单位、分档、授权、日期、来源）、问题码明细、"
        "背景记录和来源清单。\n"
        "你必须自己选择只读工具取证：写议题前调用 signal_detail 读取该议题每条信号的标签、"
        "数值和分档，不得臆造标签或数字；写 checks 与 risks 前调用 problem_detail 查看阻断"
        "与提醒；需要员工完整信息时调用 employee_detail；需要背景记录或来源时调用 "
        "source_lookup（source_id 为 NOTES 或 S1、S2…）。工具参数见工具清单的 args_schema。\n"
        "至少成功调用两个不同工具后才能提交终稿；每步只输出一个 JSON 决策对象，"
        "不得把多个 tool 决策拼在一条消息里；不要重复读取已成功读取的同一对象。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def parse_envelope(payload: dict[str, Any]) -> str:
    try:
        choices = payload["choices"]
        content = choices[0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("response misses choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("model content is empty")
    return content.strip()


def _iter_json_objects(text: str):
    """Yield every decodable JSON object in text, ignoring prose between them."""
    decoder = json.JSONDecoder()
    index = 0
    while index < len(text):
        start = text.find("{", index)
        if start < 0:
            return
        try:
            value, end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            index = start + 1
            continue
        if isinstance(value, dict):
            yield value
        index = start + max(end, 1)


def parse_decision_text(text: str) -> dict[str, Any]:
    """Parse one JSON object, tolerating trailing prose or a duplicate fence.

    A real model may append a short explanation after the decision object, or
    repeat the same object inside a ```json fence.  Accept those, but reject
    two different JSON objects so a decision is never silently truncated.
    """
    stripped = _strip_fence(text.strip())
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as first:
        decoder = json.JSONDecoder()
        try:
            parsed, end = decoder.raw_decode(stripped)
        except json.JSONDecodeError:
            raise ModelOutputError(f"model content is not JSON: {first}") from first
        trailing = stripped[end:].strip()
        if trailing:
            body = trailing
            if body.startswith("```"):
                body = body[3:].lstrip()
                if body.startswith("json"):
                    body = body[4:].lstrip()
                if body.endswith("```"):
                    body = body[:-3].rstrip()
            if body.startswith("{"):
                try:
                    second = json.loads(body)
                except json.JSONDecodeError as exc:
                    raise ModelOutputError("model content has trailing invalid JSON") from exc
                if second != parsed:
                    raise ModelOutputError(
                        "model content has multiple different JSON objects"
                    ) from first
            for extra in _iter_json_objects(body):
                if extra != parsed:
                    raise ModelOutputError(
                        "model content has multiple different JSON objects"
                    ) from first
    if not isinstance(parsed, dict):
        raise ModelOutputError("model content must be a JSON object")
    return parsed


def _strip_fence(text: str) -> str:
    if text.startswith("```"):
        text = text[3:].lstrip()
        if text.startswith("json"):
            text = text[4:].lstrip()
        if text.endswith("```"):
            text = text[:-3].rstrip()
    return text


def parse_output(content: str) -> dict[str, Any]:
    data = parse_decision_text(content)
    missing = [key for key in spec.OUTPUT_KEYS if key not in data]
    if missing:
        raise ModelOutputError(f"model output misses keys: {missing}")
    for key in ("topics", "checks", "risks"):
        if not isinstance(data[key], list):
            raise ModelOutputError(f"{key} must be an array")
    return data


def generate(config: ModelConfig, facts: dict[str, Any]) -> tuple[dict[str, Any], int]:
    transport = HttpTransport(config)
    raw = transport.post(build_messages(facts))
    output = parse_output(parse_envelope(raw))
    return output, transport.requests_made
