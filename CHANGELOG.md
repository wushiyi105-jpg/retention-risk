# Changelog

## 0.4.3 - 2026-12-16

- RR-L3-R1：Markdown 首页与摘要改称“输入信号”，按已授权/待补授权分别计数并与信号表一致；有待补授权时保留阻断提示，不再把全部输入信号误称为授权信号；概览标题改为中性“员工与输入信号概览”。
- RR-L3-R2：CLI `doctor` 支持在安装环境中从当前工作目录查找样例；CI 新增 `isolated-install` job，在全新 venv 以 `pip install .` 安装后通过正式 CLI 完成 `doctor/intake/agent/show/export/history` 合成 HTTP 闭环并上传证据。
- 修正 agent 页步数文案 5→16；新增混合授权与全部授权渲染回归测试。

## 0.4.2 - 2026-12-16

- L3：agent 初始上下文改为只给程序硬事实与议题目标（topic_id、signal_ids、分值与等级），不再预载信号明细、问题码明细、背景记录与来源清单；模型必须用只读工具取证，写议题前读取 `signal_detail`，写 checks/risks 前读取 `problem_detail`。
- L3：工具清单增加 `args_schema`；工具版本 1.0→1.1，步数上限 5→16；终稿门禁失败、决策结构不合法或未先取证时带具体反馈重试，被拒尝试不写入最终 trace；步号按已接受轨迹连续编号。
- L3：决策与终稿 JSON 解析容忍尾部说明文字或重复代码围栏，拒绝同一消息里两个不同 JSON 对象。
- L3：CLI/Web 在输入与事实校验通过后才打开 SQLite，T3 缺字段不留下空 DB；CLI 草稿与导出显式 `newline="\n"`，避免 Windows CRLF 破坏 Markdown 哈希。
- 新增回归：最小 agent 上下文、工具 args_schema、门禁失败与结构拒绝带反馈重试、稳健 JSON 解析、无效 facts 不建库。

## 0.4.1 - 2026-12-15

- RR-R1：持久化完整 case、draft、原模型稿、模型稿、门禁、计划和调用元数据；确认时从原始 case 重建 facts/门禁/标识并重渲染 Markdown。
- RR-R1：严格重放完整 Agent plan（连续步号、唯一 final、成功/失败工具、原模型稿绑定）；合法编辑保留计划、原稿和逐字段 before/after 日志，确认幂等路径也先验真。
- RR-R2：base/Agent/Web/CLI/probe 共用逐字段实时 `effective_config`；外部非空 `LLM_*` 优先、clear 只清应用 Key、空 Key 不发 Authorization。
- RR-R3：新增实际 case、确认 JSON/Markdown、模型交换、完整计划、失败恢复、编辑前后/日志和 live BYOK 证据；manifest 以原始字节 SHA256 与真实长度重读，并附单字节损坏负例。

## 0.4.0 - 2026-12-12

- 阶段 C：模型先通过 7 个只读工具取证，再写留任沟通复核计划；tool-or-final 最多 5 步，至少两个不同工具成功。
- 新增 `domain/{tools,plan,ai_settings}.py`、`run_agent_plan`、确认时工具观察重放与 `plan_sha256` / `final_sha256`。
- 新增 BYOK：SQLite 单行加密封存、掩码回显、Web 设置页与 CLI `settings show|set|clear|probe`。
- 新增七页 UI（总览/工作台/录入/报告/模型助手/设置/可靠性）与 9 张截图，含 390 宽移动端。
- 测试增至 73+9；CI 新增 agent tool-loop 证据与校验；新增 `docs/{PAGES,SELF_CHECK}.md`。
- 修正：单次与 agent 路径均复用同一 20 项门禁；未授权来源先阻断。

## 0.2.0 - 2026-12-11

- 阶段 B：程序按授权信号分档打分，算出维度分、总分、风险等级、需核实信号与议题清单。
- 新增运行时模型路径（OpenAI 兼容单次 HTTP），模型为每个给定议题写提问、核实动作、观察信号与依据。
- 新增七族 20 项门禁、SQLite 多版本存储、改稿重跑门禁、确认前摘要复核与篡改拦截。
- CLI 扩展为 8 命令，Web 扩展为 11 端点，新增计划详情页与门禁明细。
- 新增合成 HTTP 证据脚本与 CI 证据校验；样例改为 6 条信号 / 5 个议题。
- 修复：禁用话术边界、review_id 带入版本避免覆盖已确认记录、tests 包导入、门禁变异探针。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
