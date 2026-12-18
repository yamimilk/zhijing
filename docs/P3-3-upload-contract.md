# P3-3 接口契约与资料解析说明（TXT / MD / DOCX / PDF）

本文档为分支 `feature/p3-upload-parser` 的可执行契约说明。暂不涉及外部大模型调用与公网部署；测试仅使用内存生成的合成样本文档，严禁将真实教材或用户上传文件提交到 Git。

## 1. 数据模型与私有存储（Alembic 004）

- `source_documents`：记录归属 `user_id` + `project_id` 的上传原件元信息（`id = doc_*`、`filename`、`file_ext`、`file_hash`、`byte_size`、`storage_relpath`、`parser_version = local-v1`、`parse_status`、`parse_error`、`passage_count`、`version`），并对 `(user_id, project_id, file_hash)` 建立唯一约束防止重复上传。
- `source_passages.document_id`：可空外键关联 `source_documents.id`（`ON DELETE CASCADE`）。
- 原件二进制保存在仓库外本机私有目录 `~/.zhijing/uploads/<user_id>/<project_id>/<doc_id>_v<version>.bin`（测试可通过环境变量 `ZHIJING_UPLOAD_DIR` 重定向至临时目录），路径完全由服务端 ID 构造，免疫路径穿越。
- **降级提示**：执行 `alembic downgrade 003` 会删除 `source_passages.document_id` 与 `source_documents` 表，降级前请备份数据库。

## 2. 解析规则与异常隔离（`apps/api/parser.py`）

单文件上限 `5 MB`（流式读取超限返回 `413`），仅允许 `.txt`、`.md`、`.markdown`、`.docx`、`.pdf`：
- **TXT**：UTF-8-SIG / UTF-8 / GB18030 解码，按空行分段并记录起止行号（`文件名 · 第 L1–L2 行`）；含 NUL 字节或空文件标记 `failed`。
- **Markdown**：跟踪 `#` 标题层级作为章节路径，超长出处仅截断前置文件名/标题，始终保留末尾行号（`第 L1–L2 行`）。
- **DOCX**：安全解压 `word/document.xml`（防 Zip Bomb 上限 `10 MB`、拦截 `<!DOCTYPE`/`<!ENTITY` 及加密归档），按标题样式分段并记录段落号；含 `<w:tbl>` 表格时不强行拆解表格，将文档标为 `needs_review` 且生成的片段自动设 `hasConflict = true`（受 P3-2 发布门禁拦截直至人工核查）。
- **PDF**：校验 `%PDF-` 文件头；检测到 `/Encrypt` 显式标记 `failed`；严格从 `/Type /Pages -> /Type /Page -> /Contents` 页树解析真实页码（无可靠页树或使用 `/ObjStm` 时隔离为 `needs_review`）；严格校验文本编码（仅接受显式 BOM UTF-16BE 或合法 UTF-8 无控制字符，遇到 CID 码点或不可解码字节直接隔离为 `needs_review` 不入库）。
- **截断保护**：任意格式超过单次 `500` 段上限时，统一返回 `needs_review` 与明确截断提示，绝不静默伪报 `parsed`。

## 3. 接口清单（均需登录 Cookie，按 `user_id` 强隔离）

- `POST /api/workspace/projects/{pid}/documents?filename=...`（请求体为文件原始字节）：上传、哈希去重（重复返回 `409`）、私有落盘并解析生成只读原文片段，返回 `201 {"document", "passages"}`。
- `PUT /api/workspace/projects/{pid}/documents/{doc_id}/replace?filename=...`：按 `source_documents -> source_passages -> review_questions` 锁序升版替换，隔离旧版片段并自动挂起依赖的 `approved`/`pending_review` 题目（写入 `auto_suspend_doc_replace` 审计日志），提交成功后清理旧版磁盘文件。旧版片段（`passage.version < document.version`）受服务端永久冻结：禁止解除冲突、禁止抽题/出题/修订、禁止重新开启或发布。
- `DELETE /api/workspace/projects/{pid}/documents/{doc_id}`：撤销关联 `user_progress`，级联删除文档/片段/题目/日志，并删除磁盘私有文件。
- `GET /api/workspace/projects/{pid}` 响应新增 `documents` 数组。
