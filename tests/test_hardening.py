"""Trust-boundary hardening tests for retention-risk."""
from __future__ import annotations

import copy
import json

import pytest

from retention_risk.domain.ai_settings import (
    clear_key,
    effective_config,
    save_settings,
    settings_view,
)
from retention_risk.domain.engine import (
    ConfirmedVersionError,
    EditsRejected,
    TamperError,
    apply_edits,
    confirm_plan,
    run_agent_plan,
    run_plan,
)
from retention_risk.domain.facts import build_facts
from retention_risk.domain.model import HttpTransport, ModelConfig
from retention_risk.domain.store import PlanStore
from tests.fixture_model import valid_output


def _base_record(model_env, model_state, sample_case):
    output = valid_output(build_facts(sample_case))
    model_state.content = json.dumps(output, ensure_ascii=False)
    record, gate = run_plan(sample_case)
    assert gate["passed"] is True
    return record


def _agent_record(model_env, model_state, model_server, sample_case):
    output = valid_output(build_facts(sample_case))
    model_state.enqueue(
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "总览"}
    )
    model_state.enqueue(
        {
            "action": "tool",
            "tool": "signal_detail",
            "args": {"signal_id": "S01"},
            "reason": "单条信号",
        }
    )
    model_state.enqueue({"action": "final", "output": output, "reason": "成稿"})
    return run_agent_plan(
        sample_case,
        transport=HttpTransport(
            ModelConfig(base_url=model_server, model="synthetic", api_key="synthetic-key")
        ),
    )


def _save(row) -> None:
    PlanStore().save(row)


def test_confirm_rebuilds_full_facts_and_case(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    row = PlanStore().get(record["review_id"])
    row["facts"] = copy.deepcopy(row["facts"])
    row["facts"]["total_score"] = 999
    _save(row)
    with pytest.raises(TamperError):
        confirm_plan(record["review_id"])


def test_confirm_rejects_payload_changed_without_markdown(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    row = PlanStore().get(record["review_id"])
    row["payload"]["summary"] = row["payload"]["summary"] + " 额外"
    _save(row)
    with pytest.raises(TamperError):
        confirm_plan(record["review_id"])


def test_confirm_rejects_agent_final_output_tamper(
    model_env, model_state, model_server, sample_case
):
    record = _agent_record(model_env, model_state, model_server, sample_case)
    row = PlanStore().get(record["review_id"])
    row["plan"]["trace"][-1]["output"]["summary"] += " 篡改"
    _save(row)
    with pytest.raises(TamperError):
        confirm_plan(record["review_id"])


def test_confirm_rejects_missing_agent_plan(model_env, model_state, model_server, sample_case):
    record = _agent_record(model_env, model_state, model_server, sample_case)
    row = PlanStore().get(record["review_id"])
    row["plan"] = None
    _save(row)
    with pytest.raises(TamperError):
        confirm_plan(record["review_id"])


def test_base_record_has_no_agent_plan(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    row = PlanStore().get(record["review_id"])
    assert row["stage"] == "base"
    assert row["plan"] is None
    assert "agent_plan" not in row["marks"]
    assert confirm_plan(record["review_id"])["status"] == "confirmed"


def test_legal_edit_preserves_plan_and_provenance(
    model_env, model_state, model_server, sample_case
):
    record = _agent_record(model_env, model_state, model_server, sample_case)
    original = PlanStore().get(record["review_id"])
    new_summary = original["payload"]["summary"] + " 复核时保持同一事实与来源。"
    edited = apply_edits(record["review_id"], {"summary": new_summary})
    assert edited["version"] == 2
    assert edited["edited"] is True
    assert edited["stage"] == "agent"
    assert edited["plan"] == original["plan"]
    assert edited["original_output"] == original["original_output"]
    assert edited["model_output"] == original["model_output"]
    assert edited["payload"]["summary"] == new_summary
    entry = edited["edit_log"][0]
    assert entry["fields"] == ["summary"]
    assert entry["before"]["summary"] == original["payload"]["summary"]
    assert entry["after"]["summary"] == new_summary
    assert entry["before_sha256"] and entry["after_sha256"]
    confirmed = confirm_plan(edited["review_id"])
    assert confirmed["status"] == "confirmed"
    assert confirmed["plan"] == original["plan"]


def test_editing_confirmed_version_is_rejected(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    confirm_plan(record["review_id"])
    with pytest.raises(ConfirmedVersionError):
        apply_edits(record["review_id"], {"summary": record["payload"]["summary"] + " "})


def test_noop_edit_is_same_version(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    row = apply_edits(record["review_id"], {"summary": record["payload"]["summary"]})
    assert row["review_id"] == record["review_id"]
    assert row["version"] == record["version"]
    assert row["edit_log"] == []


def test_edit_log_before_value_tamper_is_detected(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    edited = apply_edits(record["review_id"], {"summary": record["payload"]["summary"] + " 复核"})
    row = PlanStore().get(edited["review_id"])
    row["edit_log"][0]["before"]["summary"] = "伪造前稿"
    _save(row)
    with pytest.raises(TamperError):
        confirm_plan(edited["review_id"])


def test_edit_rejects_unknown_key(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    with pytest.raises(EditsRejected):
        apply_edits(record["review_id"], {"magic": 1})


def test_confirm_is_idempotent(model_env, model_state, sample_case):
    record = _base_record(model_env, model_state, sample_case)
    first = confirm_plan(record["review_id"])
    second = confirm_plan(record["review_id"])
    assert first["status"] == second["status"] == "confirmed"
    assert first["review_id"] == second["review_id"]


def test_effective_config_is_per_field_and_clear_keeps_external(tmp_path, monkeypatch):
    monkeypatch.setenv("RETENTION_RISK_DB", str(tmp_path / "settings.sqlite3"))
    for key in (
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_API_KEY",
        "RETENTION_RISK_MODEL_BASE_URL",
        "RETENTION_RISK_MODEL_API_KEY",
        "RETENTION_RISK_MODEL_NAME",
    ):
        monkeypatch.setenv(key, "")
    save_settings("https://saved.example/v1", "saved-model", "sk-saved-1234")
    monkeypatch.setenv("LLM_BASE_URL", "https://external.example/v1")
    monkeypatch.setenv("LLM_MODEL", "external-model")
    config = effective_config()
    assert config.base_url == "https://external.example/v1"
    assert config.model == "external-model"
    assert config.api_key == "sk-saved-1234"
    view = settings_view()
    assert view["fields"]["base_url"]["source"].startswith("environment")
    assert view["fields"]["api_key"]["source"] == "database"
    clear_key()
    assert settings_view()["fields"]["api_key"]["has_key"] is False
    monkeypatch.setenv("LLM_API_KEY", "sk-external-9999")
    assert effective_config().api_key == "sk-external-9999"


def test_empty_key_does_not_send_authorization(model_server, model_state):
    model_state.content = "{}"
    transport = HttpTransport(
        ModelConfig(base_url=model_server, model="synthetic", api_key="", timeout=2)
    )
    transport.post([{"role": "user", "content": "ping"}])
    assert "authorization" not in model_state.last_headers


def test_explicit_key_sends_authorization(model_server, model_state):
    model_state.content = "{}"
    transport = HttpTransport(
        ModelConfig(base_url=model_server, model="synthetic", api_key="sk-test", timeout=2)
    )
    transport.post([{"role": "user", "content": "ping"}])
    assert model_state.last_headers["authorization"] == "Bearer sk-test"