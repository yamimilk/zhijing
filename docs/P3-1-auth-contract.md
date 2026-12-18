# P3-1 接口契约与迁移说明（用户登录、多用户隔离与稳定 ID）

本文档为分支 `feature/p3-auth-isolation` 的可执行契约说明，供 DeepSeek 编写/扩展测试与 Codex 审查合入核对。暂不涉及公网部署。

## 1. 认证与会话接口

所有失败响应统一返回 `{"error": "<string>"}`。会话通过服务端随机令牌（PostgreSQL `sessions` 仅存 SHA-256 哈希）配合 `HttpOnly; SameSite=Lax; Path=/` Cookie `zhijing_session` 维护，有效期 7 天。

| 接口 | 方法 | 请求体 | 成功响应 | 主要错误码 |
|---|---|---|---|---|
| `/api/auth/register` | `POST` | `{"username": string, "password": string, "displayName"?: string}` | `201` `{"user": {"id", "username", "displayName"}, "hasLegacyDemo": bool}` + `Set-Cookie` | `400` 格式/长度非法；`409` 用户名已存在（大小写不敏感） |
| `/api/auth/login` | `POST` | `{"username": string, "password": string}` | `200` `{"user": ..., "hasLegacyDemo": bool}` + `Set-Cookie` | `400` 缺少参数；`401` 用户名或密码错误 |
| `/api/auth/logout` | `POST` | 无 | `200` `{"ok": true}` 并删除会话记录与 Cookie | — |
| `/api/auth/me` | `GET` | 无 | `200` `{"user": ..., "hasLegacyDemo": bool}` | `401` 未登录或会话已失效/过期 |
| `/api/auth/claim-demo` | `POST` | 无（需登录） | `200` `{"imported": int}`（幂等复制旧 `demo-v1` 进度至当前用户） | `401` 未登录 |

规则约束：
- `username` 归一化为小写并去首尾空格，须匹配 `^[a-z0-9][a-z0-9_-]{2,31}$`。
- `password` 为严格字符串，长度 6–128 位，采用标准库 `hashlib.scrypt` 加随机 16 字节盐存储。
- 未登录、伪造或过期 Cookie 访问 `/api/auth/me`、`/api/auth/claim-demo` 及所有 `/api/projects*` 均返回 `401`。

## 2. 受保护练习接口与稳定 ID 扩展

在保持原有字段与类型不变的前提下，新增稳定内容标识 `stableId`（与目录顺序解耦）和 `version`（当前演示目录为 `1`）：

- `GET /api/projects`：每项返回 `id`, `stableId` (`prj_*`), `version`, `title`, `total`, `done`, `wrong`, `star`（整数计数，仅统计当前用户）。
- `GET /api/projects/{pid}`：返回 `id`, `stableId`, `version`, `title`, `chapters`（含 `id`, `stableId`, `title`）, `questions`（含 `id`, `stableId` (`qst_*`), `version`, `chapterId`, `before`, `after`, `done`, `wrong`, `star` 布尔值，作答前不泄漏答案与原文）。
- `POST /api/projects/{pid}/questions/{qid}/answer`：返回 `correct`, `answer`, `source`, `location`, `questionStableId`, `version`，写入当前用户的 `user_progress`。
- `PUT /api/projects/{pid}/questions/{qid}/star`：返回 `{"star": bool}`，写入当前用户的 `user_progress`。

## 3. 数据库迁移与兼容

- Alembic `002`（`apps/api/migrations/versions/v002.py`）新增 `users`、`sessions`、`user_progress` 表，保留原 `001` 的 `progress` 表，支持 `downgrade("001")` 与再次 `upgrade("head")`。
- 旧 SQLite 导入命令行支持：`node scripts/python.mjs apps.api import [username]`（不带用户名写入旧 `progress` 供后续认领；带用户名直接导入该用户的 `user_progress`）。任何非法题号或状态均整批回滚。
