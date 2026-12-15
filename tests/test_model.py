"""Model client tests for retention_risk."""
from __future__ import annotations

import json

import pytest

from retention_risk.domain import model
from retention_risk.domain.facts import build_facts
from tests.conftest import ModelState
from tests.fixture_model import valid_output


def test_config_requires_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "config.sqlite3"))
    for key in (
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_API_KEY",
        "LLM_TIMEOUT_SECONDS",
        "RETENTION_RISK_MODEL_BASE_URL",
        "RETENTION_RISK_MODEL_API_KEY",
        "RETENTION_RISK_MODEL_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(model.ModelConfigError):
        model.resolve_config()


def test_config_reads_timeout(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "config.sqlite3"))
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RETENTION_RISK_MODEL_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("RETENTION_RISK_MODEL_API_KEY", "k")
    monkeypatch.setenv("RETENTION_RISK_MODEL_NAME", "m")
    monkeypatch.setenv("RETENTION_RISK_MODEL_TIMEOUT", "7")
    config = model.resolve_config()
    assert config.timeout == 7.0
    assert config.model == "m"


def test_build_messages_carries_facts(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    messages = model.build_messages(facts)
    assert messages[0]["role"] == "system"
    assert "topic_ids" in messages[1]["content"]
    assert "ATTENDANCE" in messages[1]["content"]
    assert "output_schema" in messages[1]["content"]


def test_agent_messages_withhold_signal_details(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    messages = model.build_agent_messages(facts)
    assert messages[0]["role"] == "system"
    user = messages[1]["content"]
    assert "topic_ids" in user
    assert "ATTENDANCE" in user
    assert "output_schema" in user
    assert "近 3 月迟到次数" not in user
    assert "考勤系统导出" not in user
    assert "希望明确晋升标准" not in user
    assert "B-ORIGIN" not in user


def test_parse_decision_text_tolerates_trailing_fence() -> None:
    step = {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"}
    body = json.dumps(step, ensure_ascii=False)
    text = body + "\n\n```json\n" + body + "\n```"
    assert model.parse_decision_text(text)["tool"] == "retention_overview"


def test_parse_decision_text_tolerates_trailing_prose() -> None:
    step = {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看问题"}
    text = json.dumps(step, ensure_ascii=False) + " 下一步再看议题"
    assert model.parse_decision_text(text)["tool"] == "problem_detail"


def test_parse_decision_text_rejects_two_different_objects() -> None:
    first = {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"}
    second = {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看问题"}
    text = json.dumps(first, ensure_ascii=False) + json.dumps(second, ensure_ascii=False)
    with pytest.raises(model.ModelOutputError):
        model.parse_decision_text(text)


def test_parse_output_ok(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    raw = json.dumps(valid_output(facts), ensure_ascii=False)
    assert model.parse_output(raw)["summary"]


def test_parse_output_fenced(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    raw = "```json\n" + json.dumps(valid_output(facts), ensure_ascii=False) + "\n```"
    assert model.parse_output(raw)["topics"]


def test_parse_output_not_json() -> None:
    with pytest.raises(model.ModelOutputError):
        model.parse_output("抱歉，我无法完成")


def test_parse_output_missing_keys(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    data = valid_output(facts)
    data.pop("risks")
    with pytest.raises(model.ModelOutputError):
        model.parse_output(json.dumps(data, ensure_ascii=False))


def test_parse_output_wrong_types(sample_case: dict) -> None:
    facts = build_facts(sample_case)
    data = valid_output(facts)
    data["topics"] = "nope"
    with pytest.raises(model.ModelOutputError):
        model.parse_output(json.dumps(data, ensure_ascii=False))


def test_parse_envelope_errors() -> None:
    with pytest.raises(model.ModelOutputError):
        model.parse_envelope({"choices": []})
    with pytest.raises(model.ModelOutputError):
        model.parse_envelope({"choices": [{"message": {"content": "  "}}]})


def test_generate_success(model_env, model_state: ModelState, sample_case: dict) -> None:
    facts = build_facts(sample_case)
    model_state.content = json.dumps(valid_output(facts), ensure_ascii=False)
    output, requests = model.generate(model.resolve_config(), facts)
    assert requests == 1
    assert model_state.requests == 1
    assert len(output["topics"]) == 5


def test_generate_http_error(model_env, model_state: ModelState, sample_case: dict) -> None:
    model_state.status = 500
    with pytest.raises(model.ModelHTTPError):
        model.generate(model.resolve_config(), build_facts(sample_case))


def test_generate_timeout(model_env, model_state: ModelState, sample_case: dict) -> None:
    model_state.delay = 0.6
    monkeypatch_config = model.ModelConfig(
        base_url=model.resolve_config().base_url,
        api_key="k",
        model="m",
        timeout=0.05,
    )
    with pytest.raises(model.ModelTimeout):
        model.generate(monkeypatch_config, build_facts(sample_case))


def test_generate_bad_body(model_env, model_state: ModelState, sample_case: dict) -> None:
    model_state.raw = "<html>oops</html>"
    with pytest.raises(model.ModelOutputError):
        model.generate(model.resolve_config(), build_facts(sample_case))
