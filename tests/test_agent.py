"""Agent tool-or-final, replay, BYOK and multi-page UI tests."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from retention_risk.domain.ai_settings import (
    apply_env,
    clear_key,
    effective_config,
    save_settings,
    seal,
    settings_view,
    unseal,
)
from retention_risk.domain.engine import TamperError, confirm_plan, run_agent_plan
from retention_risk.domain.facts import build_facts
from retention_risk.domain.model import HttpTransport, ModelConfig
from retention_risk.domain.plan import PlanError
from retention_risk.domain.plan import run_agent_plan as plan_steps
from retention_risk.domain.store import PlanStore
from retention_risk.domain.tools import ToolArgumentError, ToolRegistry
from retention_risk.iface.cli import app as cli_app
from retention_risk.iface.web import app
from tests.conftest import SAMPLE_PATH
from tests.fixture_model import valid_output


def _config(base: str) -> ModelConfig:
    return ModelConfig(base_url=base, model="synthetic", api_key="synthetic-key")


def _case() -> dict:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


def _refs(case: dict) -> list[dict]:
    return [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]


def test_tools_are_disjoint_and_reject_unknown():
    case = _case()
    reg = ToolRegistry(build_facts(case), _refs(case))
    assert len(reg.describe()) == 7
    with pytest.raises(ToolArgumentError):
        reg.call("signal_detail", {"signal_id": "S-99"})
    with pytest.raises(ToolArgumentError):
        reg.call("source_lookup", {"source_id": "S9"})
    with pytest.raises(ToolArgumentError):
        reg.call("retention_overview", {"extra": 1})


def test_unknown_tool_aborts_plan():
    case = _case()

    def decide(state, trace):
        return {"action": "tool", "tool": "drop_table", "args": {}, "reason": "probe"}

    with pytest.raises(PlanError):
        plan_steps(build_facts(case), _refs(case), decide)


def test_final_before_any_tool_aborts_plan():
    case = _case()
    facts = build_facts(case)
    output = valid_output(facts)

    def decide(state, trace):
        return {"action": "final", "output": output, "reason": "直接给答案"}

    with pytest.raises(PlanError):
        plan_steps(facts, _refs(case), decide)


def test_agent_requires_two_distinct_tools():
    case = _case()
    facts = build_facts(case)
    output = valid_output(facts)
    calls = {"n": 0}

    def decide(state, trace):
        calls["n"] += 1
        if calls["n"] <= 2:
            return {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"}
        return {"action": "final", "output": output, "reason": "结论"}

    with pytest.raises(PlanError):
        run_agent_plan(case, decide=decide, store=PlanStore(":memory:"))


def test_agent_http_happy_path_and_plan_digest(model_state, model_server, tmp_path):
    case = _case()
    output = valid_output(build_facts(case))
    model_state.enqueue(
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "先看总览"}
    )
    model_state.enqueue(
        {
            "action": "tool",
            "tool": "signal_detail",
            "args": {"signal_id": "S01"},
            "reason": "看单条信号",
        }
    )
    model_state.enqueue({"action": "final", "output": output, "reason": "组织计划"})
    db = tmp_path / "agent.sqlite3"
    result = run_agent_plan(
        case, transport=HttpTransport(_config(model_server)), store=PlanStore(db)
    )
    plan = result["agent_plan"]
    assert plan["summary"]["tool_calls"] == 2
    assert plan["summary"]["tools"] == ["retention_overview", "signal_detail"]
    assert result["plan_sha256"]
    confirmed = confirm_plan(result["review_id"], store=PlanStore(db))
    assert confirmed["status"] == "confirmed"


def test_confirm_replays_tools_and_rejects_tamper(model_state, model_server, tmp_path):
    case = _case()
    output = valid_output(build_facts(case))
    model_state.enqueue(
        {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看问题"}
    )
    model_state.enqueue(
        {
            "action": "tool",
            "tool": "topic_detail",
            "args": {"topic_id": "PERFORMANCE"},
            "reason": "看议题",
        }
    )
    model_state.enqueue({"action": "final", "output": output, "reason": "成稿"})
    db = tmp_path / "tamper.sqlite3"
    result = run_agent_plan(
        case, transport=HttpTransport(_config(model_server)), store=PlanStore(db)
    )
    row = PlanStore(db).get(result["review_id"])
    assert row is not None
    plan = row["marks"]["agent_plan"]
    plan["trace"][0]["observation_sha256"] = "0" * 64
    row["marks"]["agent_plan"] = plan
    PlanStore(db).save(row)
    with pytest.raises(TamperError):
        confirm_plan(result["review_id"], store=PlanStore(db))


def test_byok_seal_save_and_effective_config(tmp_path, monkeypatch):
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "settings.sqlite3"))
    monkeypatch.setenv("RETENTION_RISK_SETTINGS_SECRET", "unit-test-secret")
    for key in (
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_API_KEY",
        "LLM_TIMEOUT_SECONDS",
        "RETENTION_RISK_MODEL_BASE_URL",
        "RETENTION_RISK_MODEL_API_KEY",
        "RETENTION_RISK_MODEL_NAME",
        "RETENTION_RISK_MODEL_TIMEOUT",
    ):
        monkeypatch.setenv(key, "")
    token = seal("sk-unit-12345678")
    assert unseal(token) == "sk-unit-12345678"
    view = save_settings("https://api.example.com/v1", "glm-4.6", "sk-unit-12345678")
    assert view["key_masked"].endswith("5678")
    assert "sk-unit" not in view["key_masked"]
    stored = settings_view()
    assert "sk-unit" not in json.dumps(stored, ensure_ascii=False)
    apply_env()
    import os

    assert not os.environ.get("LLM_API_KEY")
    config = effective_config()
    assert config.api_key == "sk-unit-12345678"
    assert settings_view()["fields"]["api_key"]["source"] == "database"

    monkeypatch.setenv("LLM_BASE_URL", "https://external.example/v1")
    monkeypatch.setenv("LLM_MODEL", "external-model")
    monkeypatch.setenv("LLM_API_KEY", "sk-external-9999")
    external = effective_config()
    assert external.base_url == "https://external.example/v1"
    assert external.model == "external-model"
    assert external.api_key == "sk-external-9999"

    clear_view = clear_key()
    assert clear_view["fields"]["api_key"]["source"].startswith("environment")
    assert effective_config().api_key == "sk-external-9999"


def test_seven_pages_and_static(tmp_path, monkeypatch):
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "web.sqlite3"))
    client = TestClient(app)
    for path in ("/", "/workbench", "/intake", "/reports-page", "/agent", "/settings", "/about"):
        response = client.get(path)
        assert response.status_code == 200, path
    assert client.get("/static/app.css").status_code == 200
    agent_page = client.get("/agent").text
    assert "模型最多 16 步" in agent_page
    assert "最多 5 步" not in agent_page
    assert client.get("/healthz").json()["status"] == "ok"


def test_agent_endpoint_maps_model_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "web2.sqlite3"))
    for key in (
        "RETENTION_RISK_MODEL_BASE_URL",
        "RETENTION_RISK_MODEL_API_KEY",
        "RETENTION_RISK_MODEL_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    client = TestClient(app)
    response = client.post("/agent/reports", json=_case())
    assert response.status_code in (409, 503)
    assert "detail" in response.json()


def test_tools_describe_carries_args_schema():
    case = _case()
    reg = ToolRegistry(build_facts(case), _refs(case))
    tools = {item["name"]: item for item in reg.describe()}
    assert tools["signal_detail"]["args_schema"] == {"signal_id": "S01"}
    assert tools["topic_detail"]["args_schema"] == {"topic_id": "ATTENDANCE"}
    assert tools["retention_overview"]["args_schema"] == {}


def test_gate_failure_retries_with_feedback_and_renumbers_steps():
    case = _case()
    facts = build_facts(case)
    good = valid_output(facts)
    broken = {**good, "summary": "太短"}
    steps = [
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "先看总览"},
        {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看问题码"},
        {"action": "final", "output": broken, "reason": "先给一版"},
        {"action": "final", "output": good, "reason": "按反馈修正"},
    ]
    seen = {"n": 0, "feedback": []}

    def decide(state, trace):
        seen["feedback"].append(state.get("feedback", ""))
        step = steps[seen["n"]]
        seen["n"] += 1
        return step

    output, trace = plan_steps(facts, _refs(case), decide)
    assert output == good
    assert [item["step"] for item in trace] == [1, 2, 3]
    assert [item["action"] for item in trace] == ["tool", "tool", "final"]
    assert seen["feedback"][0] == ""
    assert "门禁未通过" in seen["feedback"][3]


def test_final_before_tools_is_rejected_with_feedback():
    case = _case()
    facts = build_facts(case)
    output = valid_output(facts)
    steps = [
        {"action": "final", "output": output, "reason": "抢先给答案"},
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"},
        {
            "action": "tool",
            "tool": "topic_detail",
            "args": {"topic_id": "CAREER"},
            "reason": "看议题",
        },
        {"action": "final", "output": output, "reason": "成稿"},
    ]
    seen = {"n": 0, "feedback": []}

    def decide(state, trace):
        seen["feedback"].append(state.get("feedback", ""))
        step = steps[seen["n"]]
        seen["n"] += 1
        return step

    checked, trace = plan_steps(facts, _refs(case), decide)
    assert checked == output
    assert [item["step"] for item in trace] == [1, 2, 3]
    assert trace[-1]["action"] == "final"
    assert "还没有成功调用任何只读工具" in seen["feedback"][1]


def test_invalid_decision_is_rejected_with_feedback():
    case = _case()
    facts = build_facts(case)
    output = valid_output(facts)
    steps = [
        {"action": "invalid", "reason": "上一轮 JSON 无法解析：bad"},
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"},
        {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看问题"},
        {"action": "final", "output": output, "reason": "成稿"},
    ]
    seen = {"n": 0, "feedback": []}

    def decide(state, trace):
        seen["feedback"].append(state.get("feedback", ""))
        step = steps[seen["n"]]
        seen["n"] += 1
        return step

    checked, trace = plan_steps(facts, _refs(case), decide)
    assert checked == output
    assert [item["step"] for item in trace] == [1, 2, 3]
    assert "上一轮 JSON 无法解析" in seen["feedback"][1]


def test_cli_agent_invalid_facts_leaves_no_db(tmp_path):
    case = _case()
    del case["facts"]["employee"]
    bad = tmp_path / "t3.json"
    bad.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    db = tmp_path / "t3.sqlite3"
    result = CliRunner().invoke(cli_app, ["agent", "--input", str(bad), "--db", str(db)])
    assert result.exit_code == 2
    assert not db.exists()
    assert "facts.employee" in result.output
