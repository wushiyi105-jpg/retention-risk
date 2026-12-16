# 构建状态

- 阶段：C 只读取证 + tool-or-final + 20 项门禁（0.4.3 定向修复 RR-L3-R1/R2 完成，自检待远端 CI）
- 建仓时间：2026-12-10T01:12:43+08:00
- 运行时闭环：已完成（合成 HTTP 回归 + 真实模型 T1/T2/T3 记录，见 L3 案卷）
- 最终自检：见 `docs/SELF_CHECK.md`
- 当前可运行：CLI 13 命令、Web 七页 + API、7 个只读工具（带 args_schema）、16 步上限、至少两个不同工具、门禁失败带反馈重试、确认重放、BYOK、SQLite 多版本、20 项门禁、9 张截图
- L3 变更：agent 初始上下文只给硬事实与议题目标（topic_id、signal_ids、分值与等级），信号明细、问题码、背景记录与来源清单须经只读工具读取；被拒决策不写入最终 trace，步号按已接受轨迹连续编号；输入/事实校验通过后才创建 SQLite
- 证据：单次合成 HTTP、agent tool-loop、实际 case/确认 JSON+Markdown、双合法模型稿、失败恢复、编辑日志与 live BYOK 均由 CI 生成并上传 artifact；manifest 原始字节复核；真实模型 T1/T2/T3 见 L3 案卷
- 下一步：Codex L3 独立审核；G5 真实采用材料待补；接入真实 HRIS 字段字典与行业授权口径模板