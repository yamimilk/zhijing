# 知径协作约定

## 现行约定（2026-12-19 P4 调整）

- 开始前读取 CONTRIBUTING.md，核对 Issue、分支和工作树，保留用户未提交改动。
- 移动优先、跨学科、项目隔离。演示数据明确标注。事实必须能回到用户选定的原文，证据不足时停止出题。
- 先完善网页流程，再做后端与模型，上传解析最后接入。涉及公网部署的内容暂不实施。禁止把真实教材、凭据、用户数据交给评审助手或提交到 Git。模型 API 密钥只放本机环境变量。
- Codex 主控、拆分任务、编写后端并集成；Gemini 4 Neon 通过 Antigravity 编写前端；DeepSeek 编写并实际执行测试、反馈缺陷。使用本机 agent-cast，仅提供必要代码与合成数据。
- 记录各方实际意见、测试结果、复核结论、修复和剩余风险。调用失败要明确标明。AI 意见不等于 GitHub Approve。
- Codex 审查 Gemini 的前端，Gemini 审查 Codex 的后端。分别记录意见、整改和复核结论，包括同一 PR 中的前后端变更。双方无阻断项、DeepSeek 验证完成且最新提交 CI 全绿后，Codex 按授权直接使用 Merge commit 合入 main，保留原始提交。DeepSeek 调用失败不算验证完成，须如实记录并经用户明确同意后才能合入。

## 分工变更记录（保留历史，不抹除）

- **P0–P2（2026-12-18 初版至 PR #6）**：Gemini 4 Neon 写前端，Codex 写后端并负责集成，DeepSeek 编写后端测试并只读执行合并前检查；用户授权检查通过后直接合并。
- **P3 起（2026-12-18 调整）**：用户指令调整为 Gemini 4 Neon 主控并完成前后端编程，DeepSeek 负责测试，Codex 负责审查并准许合入；暂不实施公网部署，按独立 PR 依次推进三条功能主线任务（详见 docs/P3-plan.md）。该阶段 DeepSeek 调用失败，独立测试验证未完成。
- **P4 起（2026-12-18 调整）**：用户指令调整为 Claude 主控并编写前端，Codex 编写后端，DeepSeek 编写测试，Claude 与 Codex 交叉审查后合入（详见 docs/P4-plan.md）。
- **P4 再调整（2026-12-19，PR #17 起）**　Codex 主控、拆分任务、编写后端并集成；Gemini 4 Neon 通过 Antigravity 编写前端；DeepSeek 编写并实际执行测试、反馈缺陷。Codex 审查 Gemini 的前端，Gemini 审查 Codex 的后端。分别记录意见、整改和复核结论，包括同一 PR 中的前后端变更。双方无阻断项、DeepSeek 验证完成且最新提交 CI 全绿后，Codex 按授权直接使用 Merge commit 合入 main，保留原始提交。DeepSeek 调用失败不算验证完成，须如实记录并经用户明确同意后才能合入。
