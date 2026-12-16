"""Typer command line for retention_risk."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from retention_risk import __version__
from retention_risk.domain import ai_settings, spec
from retention_risk.domain.engine import (
    CaseValidationError,
    ConfirmedVersionError,
    EditsRejected,
    FactsError,
    GateFailure,
    PlanNotFound,
    TamperError,
    apply_edits,
    build_draft,
    confirm_plan,
    load_case,
    run_agent_plan,
    run_plan,
)
from retention_risk.domain.model import (
    ModelConfigError,
    ModelHTTPError,
    ModelOutputError,
    ModelTimeout,
)
from retention_risk.domain.store import PlanStore

app = typer.Typer(help="离职预警：风险预警，非招聘")
console = Console()


def _fail(message: str, code: int) -> None:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(code)


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write a model-pending draft."""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        _fail(f"输入无效：{exc}", 2)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print("状态：model_pending（尚未调用模型）")


@app.command()
def run(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Call the runtime model, gate the output and persist the plan."""
    try:
        case = load_case(input_path)
        record, gate = run_plan(case, store=db)
    except (CaseValidationError, FactsError) as exc:
        _fail(f"输入无效：{exc}", 2)
    except ModelConfigError as exc:
        _fail(f"模型未配置：{exc}", 3)
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        _fail(f"模型调用失败：{exc}", 3)
    except GateFailure as exc:
        console.print(f"[red]门禁未通过：{exc.gate['failed']}[/red]")
        raise typer.Exit(4) from exc
    console.print(f"门禁 {gate['checks_count']} 项全部通过")
    console.print(
        f"复核计划完成：{record['review_id']} 版本 {record['version']} "
        f"状态 {record['status']} 议题 {record['topic_count']} 项 阻断 {record['blocking']} 条"
    )


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Model reads evidence through tools, then writes the plan."""
    try:
        case = load_case(input_path)
        record = run_agent_plan(case, store=db)
    except (CaseValidationError, FactsError) as exc:
        _fail(f"输入无效：{exc}", 2)
    except ModelConfigError as exc:
        _fail(f"模型未配置：{exc}", 3)
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        _fail(f"模型调用失败：{exc}", 3)
    except GateFailure as exc:
        console.print(f"[red]门禁未通过：{exc.gate['failed']}[/red]")
        raise typer.Exit(4) from exc
    summary = record["agent_plan"]["summary"]
    console.print(
        f"工具 {summary['tool_calls']} 次，步骤 {summary['step_count']} 步，门禁 20 项通过"
    )
    console.print(
        f"复核计划完成：{record['review_id']} 状态 {record['status']} "
        f"议题 {record['topic_count']} 项 阻断 {record['blocking']} 条"
    )


settings_app = typer.Typer(help="BYOK 模型设置")
app.add_typer(settings_app, name="settings")


@settings_app.command("show")
def settings_show() -> None:
    console.print(json.dumps(ai_settings.settings_view(), ensure_ascii=False, indent=2))


@settings_app.command("set")
def settings_set(
    base_url: Annotated[str, typer.Option("--base-url")],
    model: Annotated[str, typer.Option("--model")],
    api_key: Annotated[str, typer.Option("--api-key")] = "",
) -> None:
    view = ai_settings.save_settings(base_url, model, api_key or None)
    console.print(json.dumps(view, ensure_ascii=False))


@settings_app.command("clear")
def settings_clear() -> None:
    console.print(json.dumps(ai_settings.clear_key(), ensure_ascii=False))


@settings_app.command("probe")
def settings_probe() -> None:
    try:
        console.print(json.dumps(ai_settings.probe_saved(), ensure_ascii=False))
    except ModelConfigError as exc:
        _fail(f"模型未配置：{exc}", 3)
    except (ModelTimeout, ModelHTTPError, ModelOutputError) as exc:
        _fail(f"探活失败：{exc}", 3)


@app.command()
def show(review_id: Annotated[str, typer.Option("--review-id", "-r")]) -> None:
    """Print the stored plan markdown."""
    row = PlanStore().get(review_id)
    if row is None:
        _fail(f"未找到复核计划：{review_id}", 5)
    console.print(row["markdown"])


@app.command()
def export(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Write the stored plan markdown to a file."""
    row = PlanStore().get(review_id)
    if row is None:
        _fail(f"未找到复核计划：{review_id}", 5)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(row["markdown"], encoding="utf-8", newline="\n")
    console.print(f"[green]已导出：{out}[/green]")


@app.command()
def revise(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    edits: Annotated[Path, typer.Option("--edits", exists=True, dir_okay=False)],
) -> None:
    """Apply a JSON patch to a plan and re-run the gates."""
    patch = json.loads(edits.read_text(encoding="utf-8"))
    try:
        record = apply_edits(review_id, patch)
    except PlanNotFound:
        _fail(f"未找到复核计划：{review_id}", 5)
    except ConfirmedVersionError as exc:
        _fail(f"已确认版本不可改：{exc}", 5)
    except EditsRejected as exc:
        _fail(f"改稿被拒：{exc}", 4)
    except TamperError as exc:
        _fail(f"存储记录校验失败：{exc}", 5)
    console.print(
        f"已生成新版本：{record['review_id']} 版本 {record['version']} 状态 {record['status']}"
    )


@app.command()
def confirm(review_id: Annotated[str, typer.Option("--review-id", "-r")]) -> None:
    """Confirm a plan after re-checking its proof digest."""
    try:
        row = confirm_plan(review_id)
    except PlanNotFound:
        _fail(f"未找到复核计划：{review_id}", 5)
    except TamperError as exc:
        _fail(f"复核失败：{exc}", 5)
    console.print(f"已确认：{row['review_id']} 状态 {row['status']}")


@app.command()
def history() -> None:
    """List stored plans."""
    rows = PlanStore().list()
    if not rows:
        console.print("暂无复核计划")
        return
    for row in rows:
        console.print(
            f"{row['review_id']} v{row['version']} {row['status']} "
            f"议题 {row['topic_count']} 阻断 {row['blocking']} {row['updated_at']}"
        )


@app.command()
def doctor() -> None:
    """Report package, sample and gate availability."""
    candidates = (
        Path(__file__).resolve().parents[2] / "examples" / "retention-risk-case.json",
        Path.cwd() / "examples" / "retention-risk-case.json",
    )
    sample = next((path for path in candidates if path.exists()), candidates[-1])
    console.print(f"package=retention_risk version={__version__}")
    console.print(f"gates={spec.GATE_CHECKS}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
