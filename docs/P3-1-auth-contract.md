# P3-1 接口契约与迁移说明（用户登录、多用户隔离与稳定 ID）

本文档为分支 `feature/p3-auth-isolation` 的可执行契约说明，供 DeepSeek 编写/扩展测试与 Codex 审查合入核对。暂不涉及公网部署。

## 1. 认证与会话接口

所有失败响应统一返回 `{"error": "<string>"}`。会话通过服务端随机令牌（PostgreSQL `sessions` 仅存 SHA-256 哈希）配合 `HttpOnly; SameSite=Lax; Path=/` Cookie `zhijing_session` 维护，有效期 7 天。

| 接口 | 方法 | 请求体 | 成功响应 | 主要错误码 |
|---|---|---|---|---|
| `/api/auth/register` | `POST` | `{"username": string, "password": string, "displayName"?: string}` | `201` `{"user": {"id", "username", "displayName"}}` + `Set-Cookie`（建用户与建会话同一事务） | `400` 格式/长度非法；`409` 用户名已存在（大小写不敏感） |
| `/api/auth/login` | `POST` | `{"username": string, "password": string}` | `200` `{"user": {"id", "username", "displayName"}}` + `Set-Cookie`（并清理全局已过期会话） | `400` 缺少参数；`401` 用户名或密码错误 |
| `/api/auth/logout` | `POST` | 无 | `200` `{"ok": true}` 并删除会话记录与 Cookie | — |
| `/api/auth/me` | `GET` | 无 | `200` `{"user": {"id", "username", "displayName"}}` | `401` 未登录或会话已失效/过期 |

安全与隔离约束：
- `username` 归一化为小写并去首尾空格，须匹配 `^[a-z0-9][a-z0-9_-]{2,31}$`。
- `password` 为严格字符串，长度 6–128 位，采用标准库 `hashlib.scrypt` 加随机 16 字节盐存储。
- 未登录、伪造或过期 Cookie 访问 `/api/auth/me` 及所有 `/api/projects*` 均返回 `401`（服务端清理数据库中已过期的会话记录，但**不在 401 响应中下发删除 Cookie 的 `Set-Cookie`**，避免跨账号切换时迟到的旧 401 误删新账号 Cookie；Cookie 删除仅由 `POST /api/auth/logout` 执行）。
- **历史 `demo-v1` 进度不通过 HTTP 向普通注册用户开放认领**（`POST /api/auth/claim-demo` 不存在），仅支持本机管理员通过 CLI 显式归属给唯一指定账号。
- 前端退出登录在服务端未确认成功前不会伪报“已退出登录”，网络失败时提示当前会话可能仍然有效并提供重试；跨账号切换通过递增 `authSessionSeq` + `AbortController` 丢弃并取消旧会话的迟到响应与旧 401。

## 2. 受保护练习接口、稳定 ID 与版本继承规则

`apps/api/demo.json` 为每个项目（`prj_*`）、章节（`chp_*`）与题目（`qst_*`）显式声明独立于可编辑文本和目录顺序的持久 `stableId` 与 `version`；`user_progress` 以 `(user_id, project_stable_id, question_stable_id)` 为复合主键和 UPSERT 唯一约束：

- **目录重排 / 插入新题**：只要题目的 `stableId` 与 `version` 不变，原有 `done` / `wrong` / `star` 精确跟随原题，不会串题或丢失。
- **题目内容版本升级（`question_version != q.version`）**：
  - `star`（收藏）跨版本保留，方便继续追踪重点；
  - `done` / `wrong` 对新版本视为未作答（`false`），避免旧版本作答记录误标为已掌握新版本内容，重新作答后更新 `question_version` 与 `correct`。
- 接口返回在保持原有字段与类型不变的前提下新增 `stableId` 与 `version`：
  - `GET /api/projects`：`id`, `stableId` (`prj_*`), `version`, `title`, `total`, `done`, `wrong`, `star`（整数计数）。
  - `GET /api/projects/{pid}`：`id`, `stableId`, `version`, `title`, `chapters`（含 `id`, `stableId`, `title`）, `questions`（含 `id`, `stableId` (`qst_*`), `version`, `chapterId`, `before`, `after`, `done`, `wrong`, `star` 布尔值，作答前不泄漏答案与原文）。
  - `POST /api/projects/{pid}/questions/{qid}/answer`：`correct`, `answer`, `source`, `location`, `questionStableId`, `version`。
  - `PUT /api/projects/{pid}/questions/{qid}/star`：`{"star": bool}`。

## 3. 数据库迁移、旧进度归属与回滚注意事项

- Alembic `002`（`apps/api/migrations/versions/v002.py`）新增 `users`、`sessions`、`user_progress`、`legacy_claims` 表，保留原 `001` 的 `progress` 表。
- **回滚提醒**：执行 `alembic downgrade 001` 会删除 `legacy_claims`、`user_progress`、`sessions` 与 `users` 表及其数据，降级前必须先完整备份 PostgreSQL 数据库。
- 本机管理员 CLI：
  - `node scripts/python.mjs apps.api import [username]`：不带用户名写入旧 `progress`；带用户名映射稳定 ID 后直接导入指定用户的 `user_progress`（遇非法行整批回滚）。
  - `node scripts/python.mjs apps.api claim-demo <username>`：将 PostgreSQL 中既有 `progress(profile='demo-v1')` 独占归属并导入到指定账号（由 `legacy_claims` 唯一约束保证不可被第二账号重复认领；对原归属账号可幂等重试）。
