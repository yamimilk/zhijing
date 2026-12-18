# P3-2 接口契约与审核状态机说明（考点抽取、原文证据校验与审核流）

本文档为分支 `feature/p3-extraction-review` 的可执行契约说明。按用户决策，本阶段只实现前后端流程、程序化原文证据校验、确定性规则候选抽取与审核状态机，**暂不接入外部大模型 API 调用**，暂不实施公网部署。

## 1. 数据模型与 Alembic 003

- `user_projects`：个人项目（`id = prj_u_*`，归属 `user_id`，带 `version`）。
- `source_passages`：只读原文片段（`id = src_*`，归属 `user_id` + `project_id`，含 `source_hash`、`has_conflict`、`conflict_note`）。
- `review_questions`：挖空候选与已发布题（`id = qst_u_*` 同时作为持久 `stableId`，记录 `start_offset`、`end_offset`、`before_text`、`answer_text`、`after_text`、`status`、`version`）。
- `review_audit_logs`：每次创建、抽取、修订、审核流转与冲突自动挂起的不可变审计记录。
- **降级提示**：执行 `alembic downgrade 002` 将删除上述 4 张表及其数据，降级前必须备份数据库。

## 2. 程序化原文证据校验门禁（`apps/api/review.py`）

无论手工建题、规则抽取、修订或审核发布，均强制通过服务端程序检查（人工与审核流不可绕过）：
1. 关联 `source_passages` 必须归属当前 `user_id` 且属于同一 `project_id`（跨用户/跨项目统一 `404`）。
2. `0 <= start_offset < end_offset <= len(source_content)`，且起止位置为严格整数。
3. `answer = source_content[start_offset:end_offset]` 非空、无首尾空白且长度不超过 `8192`（与练习提交接口一致）；剩余上下文 `len((before + after).strip()) >= 4`。
4. 逐字回读：`before + answer + after == source_content`（前后端统一按 Unicode 码点计数偏移，兼容表情符号与增补平面字符）。
5. 发布额外门禁：若关联原文 `has_conflict == True`，严禁通过发布（返回 `400`）；标记冲突与状态流转按统一锁序（`source_passages -> review_questions`）行锁串行执行，支持 `expectedVersion` 乐观锁防并发误发布（版本变化返回 `409`）。
6. 规则抽取若在原文中未命中可唯一回读的考点证据，返回 `created: []` 与明确 `gapReason`（停止出题）。

## 3. 审核状态机与接口清单

合法流转：
- `draft` --`submit`--> `pending_review`
- `draft` / `pending_review` --`reject`--> `rejected`
- `pending_review` --`approve`--> `approved`（仅此状态进入 `/api/projects*` 练习题库）
- `pending_review` / `approved` --`suspend`--> `suspended`（立即退出练习题库）
- `rejected` --`reopen`--> `draft`；`suspended` --`reopen`--> `pending_review`

主要接口（均需登录 Cookie，按 `user_id` 强隔离）：
- `POST / GET /api/workspace/projects`、`GET / DELETE /api/workspace/projects/{pid}`
- `POST /api/workspace/projects/{pid}/passages`、`PUT .../passages/{sid}/conflict`、`DELETE .../passages/{sid}`
- `POST /api/workspace/projects/{pid}/passages/{sid}/extract`（确定性规则抽题，幂等去重）
- `POST /api/workspace/projects/{pid}/questions`、`PATCH .../questions/{qid}`（修订并升版回待审）、`POST .../questions/{qid}/transition`
- 既有 `/api/projects` 与 `/api/projects/{pid}` 同步透出个人项目（`isDemo: false`）及其 `approved` 题目，沿用 P3-1 稳定 ID 与版本继承规则（修订升版保留 `star`，重置 `done`/`wrong`）。
