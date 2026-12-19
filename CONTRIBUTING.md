# 提交与合并

1. 用 Issue 写清范围和验收条件。从最新 main 建立 feature/、fix/ 或 chore/ 分支，每个 PR 聚焦一个需求。
2. 只暂存必要文件。运行 git diff --cached --check，逐项核对清单和内容，尤其是私人资料、路径、密钥与日志。忽略规则不能代替检查。
3. 按 Conventional Commits 提交，例如 feat(quiz): 支持错题重练。按 README 执行测试，再推送功能分支并创建关联 Issue 的 PR。
4. 现行分工（P4 起）：Claude 主控、拆分任务、编写前端并负责集成与自测；Codex 编写后端；DeepSeek 编写与执行测试验证，反馈缺陷与风险。助手之间通过本机 agent-cast 协作，调用失败须如实记录。仅向助手提供任务必要的源码和合成数据。
5. 合入前由 Claude 与 Codex 交叉审查：Claude 审查 Codex 写的后端，Codex 审查 Claude 写的前端和集成结果。核对最新提交、CI 全绿、DeepSeek 测试验证完成、双方都确认无阻断问题后，由 Claude 使用 Merge commit 合并进 main，保留原始提交。DeepSeek 调用失败不算验证完成，须如实标明并经用户明确同意后才能合入。暂不实施公网部署与自动部署。服务端分支保护不可用时人工核对。
6. 合并后同步 main，确认不再需要分支后清理。密钥与用户资料只存放在仓库外。

## 分工变更记录

- **P0–P2（截至 PR #6）**：前后端并行，Gemini 4 Neon 负责前端，Codex 负责后端、集成及评审意见复核，DeepSeek 负责后端测试和只读合并前检查；用户授权检查通过后直接合并。
- **P3 起（2026-12-18）**：调整为 Gemini 4 Neon 主控并完成前后端编程（推分支不自合），DeepSeek 负责测试，Codex 负责准许合入。历史记录永久保留，不覆盖旧阶段说明。
  - 执行情况：PR #9、#10、#12、#14 均由 Codex 审查后合入。DeepSeek 在该阶段两次调用失败（无头模式缺少 API 密钥、账号模式未登录），测试实际由 Gemini 4 Neon 编写，DeepSeek 独立验证未完成。
- **P4 起（2026-12-18 调整）**：用户指令调整为 Claude 主控并编写前端，Codex 编写后端，DeepSeek 编写测试；Claude 与 Codex 交叉审查后合入。协作改用本机 agent-cast 技能（经实测 Codex 与 DeepSeek Harness 均可连通）。范围见 [P4 规划](docs/P4-plan.md)。
