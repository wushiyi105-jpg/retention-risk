# 离职预警

风险预警，非招聘。本仓从「HR/招聘」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 C 完成（0.4.3）：运行时模型先通过 7 个只读工具取证，再写留任沟通复核计划。程序按授权信号规则打分并给定**需人工核实的议题**；agent 初始上下文只给硬事实与议题目标，信号明细与问题码须经工具读取；模型最多 16 步，至少两个不同工具成功后才能交终稿，门禁失败或决策不合法时带反馈重试；终稿经七族 20 项门禁校验后落库，确认时重放工具观察。

## 核心模型任务

> 基于用户授权信号组织需人工核实的留任沟通议题

正式产物：留任沟通复核计划

职责分工是硬边界：考勤/绩效/投入/薪酬/发展五个维度的分档打分、维度分、总分、风险等级、需核实信号、问题码、议题集合一律由 `domain/facts.py` 算出，模型不得增删议题或改写数字；模型只负责为每个议题写提问、核实动作、观察信号与依据，并给出沟通前动作和误判风险。禁止出现辞退、劝退、调岗、降薪、离职预测等结论性话术。

## 硬事实与来源

行为信号(考勤/绩效/沟通)规则打分。样例为合成数据，只用于演示与测试；正式使用须标注授权来源、采集日期、版本。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

export RETENTION_RISK_MODEL_BASE_URL=http://127.0.0.1:8001/v1
export RETENTION_RISK_MODEL_API_KEY=synthetic-key
export RETENTION_RISK_MODEL_NAME=synthetic-model

python -m retention_risk run --input examples/retention-risk-case.json
python -m retention_risk show --review-id RR-XXXXXXXXXXXX
python -m retention_risk confirm --review-id RR-XXXXXXXXXXXX
uvicorn retention_risk.iface.web:app --reload
```

模型配置支持逐字段外部环境优先：`LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` / `LLM_TIMEOUT_SECONDS`，也兼容旧的 `RETENTION_RISK_MODEL_*`。设置页保存 SQLite 时不写入进程环境；清除应用 Key 不会删除外部显式 Key。

## 接口

CLI 13 命令：`intake` / `run` / `agent` / `show` / `export` / `revise` / `confirm` / `history` / `doctor`，以及 `settings show|set|clear|probe`；退出码 2 输入、3 模型、4 门禁、5 状态冲突。

Web 七页 + API：`GET /`、`/workbench`、`/intake`、`/reports-page`、`/agent`、`/settings`、`/about`、`/reports/{id}/page`；`POST /agent/reports`、`POST /reports`、`POST /sample`、`GET /reports/{id}`、`GET /reports/{id}/sheet`、`POST /reports/{id}/edits`、`POST /reports/{id}/confirm`、`GET|POST /api/settings`、`POST /api/settings/probe|clear`。

## 门禁

20 项，分七族：结构（6）、议题与信号覆盖（4）、数字照抄（4）、引用回溯（2）、核实动作（1）、锚点（2）、禁用话术（1）。`domain/gate.py` 的 `GATE_CHECKS=20` 与 CLI 汇总行、Web KPI、模板、CI 证据断言共用同一常量。

## 输入样例

`examples/retention-risk-case.json` 为合成样例（`facts.synthetic=true`），员工与信号均为虚构。请勿把它当作真实员工记录。

## 目录

```text
retention_risk/
  domain/       spec / facts / model / gate / render / store / engine
  iface/        Typer CLI / FastAPI Web
  templates/    七页模板与计划详情
examples/       合成输入
scripts/        单次与 agent 合成 HTTP 证据脚本
docs/           商用标准、AI 能力边界、构建状态
tests/          契约、事实、模型、门禁、流程测试
```

## 开发边界

- Python 3.10+；依赖用途与运行/开发区分见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- 用合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 作者

Ophelia Hartwell · GitHub @wushiyi105-jpg · CandiceUrbanova@outlook.com
