"""Isolated-install CLI evidence: installed package -> agent -> show/export/history."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import retention_risk
from retention_risk.domain.facts import build_facts

ROOT = Path(__file__).resolve().parents[1]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_sha(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha(text.encode("utf-8"))


def _fixture_output(facts: dict[str, Any]) -> dict[str, Any]:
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


def _build_steps(case: dict[str, Any]) -> list[dict[str, Any]]:
    output = _fixture_output(build_facts(case))
    return [
        {"action": "tool", "tool": "retention_overview", "args": {}, "reason": "先看总览"},
        {
            "action": "tool",
            "tool": "signal_detail",
            "args": {"signal_id": "S01"},
            "reason": "看单条信号",
        },
        {"action": "tool", "tool": "problem_detail", "args": {}, "reason": "看阻断与提醒"},
        {"action": "final", "output": output, "reason": "组织留任沟通计划"},
    ]


class _ModelHandler(BaseHTTPRequestHandler):
    steps: list[dict[str, Any]] = []
    counter: dict[str, int] = {"n": 0}

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        index = min(self.counter["n"], len(self.steps) - 1)
        self.counter["n"] += 1
        content = json.dumps(self.steps[index], ensure_ascii=False)
        body = json.dumps(
            {"choices": [{"message": {"content": content}}]}, ensure_ascii=False
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


def _run(
    step: str,
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 60,
) -> tuple[dict[str, Any], subprocess.CompletedProcess[str]]:
    start = time.perf_counter()
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    elapsed = round((time.perf_counter() - start) * 1000, 1)
    record = {
        "step": step,
        "argv": argv,
        "cwd": str(cwd),
        "exit_code": proc.returncode,
        "duration_ms": elapsed,
        "stdout_bytes": len(proc.stdout.encode("utf-8")),
        "stdout_sha256": _sha(proc.stdout.encode("utf-8")),
        "stderr_bytes": len(proc.stderr.encode("utf-8")),
        "stderr_sha256": _sha(proc.stderr.encode("utf-8")),
        "stdout_head": proc.stdout[:800],
        "stderr_head": proc.stderr[:400],
    }
    return record, proc


def main() -> int:
    started = time.perf_counter()
    repo = ROOT.resolve()
    workdir = Path(tempfile.mkdtemp(prefix="retention-risk-isolated-"))
    sample_dir = workdir / "examples"
    sample_dir.mkdir(parents=True)
    sample = sample_dir / "retention-risk-case.json"
    shutil.copyfile(repo / "examples" / "retention-risk-case.json", sample)
    case = json.loads(sample.read_text(encoding="utf-8"))
    steps = _build_steps(case)
    _ModelHandler.steps = steps
    _ModelHandler.counter = {"n": 0}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ModelHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"

    cli = Path(sys.executable).with_name("retention_risk")
    if not cli.exists():
        cli = Path(shutil.which("retention_risk") or "")
    if not cli.is_file():
        print("retention_risk console script not found", file=sys.stderr)
        return 2

    db = workdir / "plans.sqlite3"
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    for key in list(env):
        if key.startswith("LLM_"):
            env.pop(key, None)
    env.update(
        {
            "RETENTION_RISK_DB": str(db),
            "RETENTION_RISK_MODEL_BASE_URL": base_url,
            "RETENTION_RISK_MODEL_API_KEY": "synthetic-key",
            "RETENTION_RISK_MODEL_NAME": "synthetic-model",
        }
    )
    commands: list[dict[str, Any]] = []
    try:
        doctor_rec, doctor = _run("doctor", [str(cli), "doctor"], cwd=workdir, env=env)
        commands.append(doctor_rec)
        intake_rec, intake = _run(
            "intake",
            [str(cli), "intake", "--input", str(sample), "--out", str(workdir / "draft.json")],
            cwd=workdir,
            env=env,
        )
        commands.append(intake_rec)
        agent_rec, agent = _run(
            "agent",
            [str(cli), "agent", "--input", str(sample), "--db", str(db)],
            cwd=workdir,
            env=env,
        )
        commands.append(agent_rec)
        review_id = ""
        marker = "复核计划完成："
        if marker in agent.stdout:
            review_id = agent.stdout.split(marker, 1)[1].split()[0].strip()
        show_rec, show = _run("show", [str(cli), "show", "-r", review_id], cwd=workdir, env=env)
        commands.append(show_rec)
        export_path = workdir / "plan.md"
        export_rec, export = _run(
            "export",
            [str(cli), "export", "-r", review_id, "--out", str(export_path)],
            cwd=workdir,
            env=env,
        )
        commands.append(export_rec)
        history_rec, history = _run("history", [str(cli), "history"], cwd=workdir, env=env)
        commands.append(history_rec)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    export_bytes = export_path.read_bytes() if export_path.exists() else b""
    export_text = export_bytes.decode("utf-8", errors="replace")
    draft = json.loads((workdir / "draft.json").read_text(encoding="utf-8"))
    stored_markdown = ""
    db_status = ""
    if db.exists():
        conn = sqlite3.connect(db)
        row = conn.execute(
            "SELECT status, markdown FROM plans WHERE review_id = ?", (review_id,)
        ).fetchone()
        conn.close()
        if row:
            db_status, stored_markdown = row[0], row[1]

    module_file = Path(retention_risk.__file__).resolve()
    editable = str(module_file).startswith(str(repo)) or "site-packages" not in str(module_file)
    dist = importlib.metadata.distribution("retention_risk")
    try:
        direct_url = dist.read_text("direct_url.json") or ""
    except (FileNotFoundError, OSError):
        direct_url = ""
    freeze = subprocess.run(
        [sys.executable, "-m", "pip", "freeze"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    checks = {
        "console_script_found": True,
        "installed_outside_repo": not editable,
        "doctor_exit_0": doctor.returncode == 0,
        "intake_exit_0": intake.returncode == 0,
        "agent_exit_0": agent.returncode == 0,
        "show_exit_0": show.returncode == 0,
        "export_exit_0": export.returncode == 0,
        "history_exit_0": history.returncode == 0,
        "review_id_present": review_id.startswith("RR-"),
        "draft_model_pending": draft.get("status") == "model_pending",
        "http_requests_4": _ModelHandler.counter["n"] == 4,
        "export_lf_only": b"\r\n" not in export_bytes and export_bytes.count(b"\n") > 0,
        "export_authorization_counts": (
            "输入信号 6 条（已授权 5 条 / 待补授权 1 条）" in export_text
            and "授权信号 6 条" not in export_text
        ),
        "db_matches_export": stored_markdown == export_text and db_status == "model_validated",
        "history_lists_review": review_id in history.stdout,
        "show_non_empty": bool(show.stdout.strip()),
        "freeze_exit_0": freeze.returncode == 0,
    }
    evidence = {
        "synthetic": True,
        "mode": "isolated-install-cli-agent",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_commit_env": os.environ.get("GITHUB_SHA"),
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "runner_os": os.environ.get("RUNNER_OS"),
        "python": {
            "executable": sys.executable,
            "version": sys.version,
            "prefix": sys.prefix,
            "base_prefix": sys.base_prefix,
        },
        "package": {
            "name": "retention_risk",
            "version": retention_risk.__version__,
            "distribution_version": dist.version,
            "module_file": str(module_file),
            "editable": editable,
            "direct_url": direct_url.strip(),
            "install_method": "fresh venv + pip install --no-cache-dir .",
        },
        "pip_freeze": freeze.stdout.splitlines(),
        "workdir": str(workdir),
        "db": {
            "path": str(db),
            "bytes": db.stat().st_size if db.exists() else 0,
            "sha256": _sha(db.read_bytes()) if db.exists() else "",
        },
        "model": {
            "mode": "loopback synthetic OpenAI-compatible HTTP",
            "base_url": base_url,
            "model": "synthetic-model",
            "http_requests": _ModelHandler.counter["n"],
            "api_key": "synthetic-key (not a real credential)",
        },
        "commands": commands,
        "review_id": review_id,
        "artifacts": {
            "draft": {
                "path": "draft.json",
                "bytes": (workdir / "draft.json").stat().st_size,
                "sha256": _sha((workdir / "draft.json").read_bytes()),
            },
            "export_markdown": {
                "path": "plan.md",
                "bytes": len(export_bytes),
                "sha256": _sha(export_bytes),
                "lf": export_bytes.count(b"\n"),
                "crlf": export_bytes.count(b"\r\n"),
            },
            "show_stdout": {
                "bytes": len(show.stdout.encode("utf-8")),
                "sha256": _sha(show.stdout.encode("utf-8")),
            },
            "history_stdout": {
                "bytes": len(history.stdout.encode("utf-8")),
                "sha256": _sha(history.stdout.encode("utf-8")),
            },
        },
        "checks": checks,
        "all_checks_passed": all(checks.values()),
        "human_interventions": 0,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    target = Path(
        os.environ.get("RETENTION_RISK_ISOLATED_EVIDENCE")
        or (workdir / "isolated-install-evidence.json")
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"all_checks_passed": evidence["all_checks_passed"], "review_id": review_id,
                      "evidence": str(target), "export_sha256":
                      evidence["artifacts"]["export_markdown"]["sha256"]}, ensure_ascii=False))
    return 0 if evidence["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())