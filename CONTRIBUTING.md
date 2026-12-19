# 提交与合并

1. 用 Issue 写清范围和验收条件。从最新 main 建立 feature/、fix/ 或 chore/ 分支，每个 PR 聚焦一个需求。
2. 只暂存必要文件。运行 git diff --cached --check，逐项核对清单和内容，尤其是私人资料、路径、密钥与日志。忽略规则不能代替检查。
3. 按 Conventional Commits 提交，例如 feat(quiz): 支持错题重练。按 README 执行测试，再推送功能分支并创建关联 Issue 的 PR。
4. Codex 主控、拆分任务、编写后端并集成；Gemini 4 Neon 通过 Antigravity 编写前端；DeepSeek 编写并实际执行测试、反馈缺陷。通过本机 agent-cast 协作，只分享任务必要源码与合成数据。
5. Codex 审查 Gemini 的前端，Gemini 审查 Codex 的后端。分别记录意见、整改和复核结论，包括同一 PR 中的前后端变更。双方无阻断项、DeepSeek 验证完成且最新提交 CI 全绿后，Codex 按授权直接使用 Merge commit 合入 main，保留原始提交。DeepSeek 调用失败不算验证完成，须如实记录并经用户明确同意后才能合入。服务端分支保护不可用时人工核对。不自动部署。
6. 合并后同步 main，确认不再需要分支后清理。密钥与用户资料只存放在仓库外。

## 分工变更记录

- **P0–P2（截至 PR #6）**：前后端并行，Gemini 4 Neon 负责前端，Codex 负责后端、集成及评审意见复核，DeepSeek 负责后端测试和只读合并前检查；用户授权检查通过后直接合并。
- **P3 起（2026-12-18）**：调整为 Gemini 4 Neon 主控并完成前后端编程（推分支不自合），DeepSeek 负责测试，Codex 负责准许合入。历史记录永久保留，不覆盖旧阶段说明。
  - 执行情况：PR #9、#10、#12、#14 均由 Codex 审查后合入。DeepSeek 在该阶段两次调用失败（无头模式缺少 API 密钥、账号模式未登录），测试实际由 Gemini 4 Neon 编写，DeepSeek 独立验证未完成。
- **P4 起（2026-12-18 调整）**：用户指令调整为 Claude 主控并编写前端，Codex 编写后端，DeepSeek 编写测试；Claude 与 Codex 交叉审查后合入。协作改用本机 agent-cast 技能（经实测 Codex 与 DeepSeek Harness 均可连通）。范围见 [P4 规划](docs/P4-plan.md)。
- **P4 再调整（2026-12-19，PR #17 起）**　Codex 主控、拆分任务、编写后端并集成；Gemini 4 Neon 通过 Antigravity 编写前端；DeepSeek 编写并实际执行测试、反馈缺陷。Codex 审查 Gemini 的前端，Gemini 审查 Codex 的后端。分别记录意见、整改和复核结论，包括同一 PR 中的前后端变更。双方无阻断项、DeepSeek 验证完成且最新提交 CI 全绿后，Codex 按授权直接使用 Merge commit 合入 main，保留原始提交。DeepSeek 调用失败不算验证完成，须如实记录并经用户明确同意后才能合入。
