"""Runtime model client for the retention-risk review plan."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from retention_risk.domain import spec

SYSTEM_PROMPT = """你是离职预警场景的沟通准备助手：把程序算好的「需核实议题」写成留任沟通复核计划。

硬规则：
1. topics 的 topic_id 必须与输入的 topic_ids 完全一致，不得增加、删除、改名或合并。
2. summary 必须原样包含：信号 N 条、风险等级 X、总分 S、议题 T 项、需核实 K 项，数字照抄输入。
3. 每个 topic 的 ask 以「？」结尾，且必须落在该议题对应维度上，不得跨维度提问。
4. 每个 topic 的 signal_ids 必须取自该议题给出的 signal_ids，不得引用其他议题的信号，也不得遗漏。
5. verify 写清要核实什么、找谁核实、核对哪份记录；watch_for 写沟通中要观察的具体信号。
6. reason 必须带该议题的信号编号，并可引用程序给出的分值与等级。
7. checks 是沟通前的准备动作，risks 是误判与合规风险；不得给出任何对员工的结论性评价。
8. 禁止出现：建议辞退、建议劝退、直接开除、预判离职、必然离职、一定会走、
   绩效不合格结论、建议降薪、建议调岗、自动化决策。
9. 你只提出需要人工核实与沟通的议题，不做离职预测，不替代管理者做人事决定。"""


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

    @classmethod
    def from_env(cls) -> ModelConfig:
        base_url = (
            os.environ.get("RETENTION_RISK_MODEL_BASE_URL")
            or os.environ.get("LLM_BASE_URL", "")
        ).strip()
        api_key = (
            os.environ.get("RETENTION_RISK_MODEL_API_KEY")
            or os.environ.get("LLM_API_KEY", "")
        ).strip()
        model = (
            os.environ.get("RETENTION_RISK_MODEL_NAME")
            or os.environ.get("LLM_MODEL", "")
        ).strip()
        if not base_url or not api_key or not model:
            raise ModelConfigError(
                "RETENTION_RISK_MODEL_BASE_URL / RETENTION_RISK_MODEL_API_KEY / "
                "RETENTION_RISK_MODEL_NAME must be set"
            )
        timeout = float(os.environ.get("RETENTION_RISK_MODEL_TIMEOUT", "60") or 60)
        return cls(base_url=base_url, api_key=api_key, model=model, timeout=timeout)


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
        request = urllib.request.Request(
            self.config.base_url.rstrip("/") + "/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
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


def probe_model() -> dict[str, Any]:
    """Single tiny call used by BYOK settings to verify connectivity."""
    config = ModelConfig.from_env()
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
        "output_schema": {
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
        },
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


def parse_envelope(payload: dict[str, Any]) -> str:
    try:
        choices = payload["choices"]
        content = choices[0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("response misses choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("model content is empty")
    return content.strip()


def parse_output(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1])
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelOutputError("model content is not a JSON object") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("model output must be a JSON object")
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
