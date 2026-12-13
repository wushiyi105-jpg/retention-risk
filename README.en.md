# 离职预警

风险预警，非招聘. This repository is an independent task tool for the "HR/招聘" domain, not a generic chat wrapper.

## Stage

Stage A: original repository skeleton. The runtime model path is not implemented yet. The CLI and Web entry points currently validate input, summarize deterministic facts, and emit a `model_pending` draft only. Stage B will add the real model call, confirmation, persistence, and export.

## Core model task

> 基于用户授权信号组织需人工核实的留任沟通议题

Formal artifact: 留任沟通复核计划

The model performs semantic judgement, evidence selection, attribution, routing, or generation. Amounts, ratios, thresholds, and eligibility are computed by code first and cannot be rewritten by the model. Missing model configuration, timeouts, invalid output, and unknown references keep an explicit failure state; they never fabricate success.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m retention_risk intake --input examples/retention-risk-case.json --out draft.json
uvicorn retention_risk.iface.web:app --reload
```

## Author

Ophelia Hartwell · GitHub @wushiyi105-jpg · CandiceUrbanova@outlook.com
