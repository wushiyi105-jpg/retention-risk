# AI 能力边界

- 批次：`next40-20261210`
- 任务 ID：`next40-24-retention-risk-20261210`
- 当前阶段：C（只读取证 + tool-or-final + 20 项门禁，0.4.2）
- 核心模型任务：基于用户授权信号组织需人工核实的留任沟通议题
- 正式产物：留任沟通复核计划

## 模型职责

模型先通过 7 个只读工具读取授权信号、维度、议题与问题证据，再在程序给定的事实范围内完成三件事：

1. 为每个**程序给定的议题**（topic_id 固定，不得增删）写一个可当面问出的沟通提问，落在该议题对应维度。
2. 写清要核实什么、找谁核实、核对哪份记录，以及沟通中要观察的具体信号。
3. 给整体说明、沟通前准备动作与误判/合规风险。

模型不负责：打分、风险定级、决定议题、判断去留、给人事建议。这些一律由 `domain/facts.py` 用内置分档规则算出。

## 规则职责

行为信号(考勤/绩效/沟通)按维度分档（ATTENDANCE / PERFORMANCE / ENGAGEMENT / COMPENSATION / CAREER）取最高档、乘权重、求和，得到维度分与总分，再按阈值给出风险等级（高 ≥13、中 ≥5、低 <5）；同时算出需核实信号、单一信号提醒（R-SPARSE）、过期提醒（R-STALE）、未授权阻断（B-ORIGIN）与缺少背景记录提醒（R-NO-CONTEXT）。

## 只读工具与协议

7 个工具：`retention_overview`、`employee_detail`、`signal_detail`、`dimension_detail`、`topic_detail`、`problem_detail`、`source_lookup`，工具清单带 `args_schema`。agent 模式初始上下文只给程序硬事实、议题目标（topic_id 与 signal_ids）和输出结构，不预载信号明细、问题码明细、背景记录与来源清单；模型必须调用工具取证后再写终稿。每步只能输出 `tool` 或 `final`；最多 16 步，至少两个不同工具成功后才能给终稿；决策结构不合法或终稿门禁失败时带具体反馈重试，被拒尝试不写入最终 trace；未知工具或越界参数直接 409/422。确认时重放全部成功工具观察并比对 sha256。

## 20 项门禁

- G1 结构（6）：summary 150–450；议题条数与字段集；提问 20–120 且以「？」结尾；verify 20–120；watch_for 15–80；checks / risks 条数与长度。
- G2 覆盖（4）：议题集合与程序严格相等；信号必须属于本议题维度；每条信号被本维度议题引用；summary 写明风险等级与人工核实。
- G3 数字（4）：信号条数、风险等级、议题数、总分照抄。
- G4 回溯（2）：引用的信号都存在；reason 带本议题全部信号编号。
- G5 可执行（1）：verify 含核实动作词。
- G6 锚点（2）：summary 带需核实条数；checks 带核实动作与数量。
- G7 禁用话术（1）：不得出现辞退、劝退、开除、预判离职、降薪、调岗、自动化决策等结论性表述。

## 当前证据

- 合成样例 6 条信号 → 5 个议题（ATTENDANCE / PERFORMANCE / ENGAGEMENT / COMPENSATION / CAREER），总分 12.0、风险等级 中、阻断 1 条（S02 未授权）、提醒 3 条（S05 过期、S03/S05 单信号）。
- CLI 13 命令、Web 七页 + API、SQLite 多版本、改稿重跑门禁、确认前摘要复核全部有测试覆盖。
- 远端 CI 双版本执行 ruff、pytest、单次合成 HTTP 证据与 agent tool-loop 证据，两份证据均作 artifact 上传。
- 7 页 UI、9 张截图（含 390 宽移动端），BYOK 已接 Web 设置页与 CLI settings。
- 真实模型 T1/T2/T3 运行记录见 L3 案卷 `reviews/next40-l3-20261215/projects/retention-risk/`。