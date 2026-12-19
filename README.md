# 知径 · Zhijing

移动优先的通用资料刷题应用，使用 Vue 3、FastAPI、SQLAlchemy、Alembic 和 PostgreSQL 17。当前仅供本机或可信内网使用。已实现多账号登录与数据隔离、合成演示题库（apps/api/demo.json）、资料上传解析（TXT / Markdown / DOCX / PDF）、规则考点抽取、原文证据校验与人工审核，审核通过的题目进入练习题库（答错或主动收藏后再进入错题本与收藏夹）。审核工作台支持[AI 候选题生成](docs/P4-1-llm-contract.md)。未配置时保留规则抽取与手工出题。确认后才会将所选片段发送给指定接收方，结果仍需人工审核。

[补充开发计划与验收范围](docs/P0-backlog.md) · [学习管理、审核模型及上传限制](docs/P0-usage.md)

[P1 项目、题库、模拟考试、趋势和模型配置](docs/P1-usage.md)

## 用自己的学习资料创建题库

登录后在首页「我的学习项目」输入项目名并新建。上传文件，核对本地提取的原文，含 OCR 的资料先对照原件解除隔离。进入「个人模型」分别配置生成与独立审核模型。可选 DeepSeek、OpenAI、Gemini 的兼容接口，填写服务商提供的模型 ID 和 API Key。出题与审核需要不同模型，可以来自同一提供商。未设置的角色沿用账号默认配置。

点击「生成记忆题」前查看接收主机，确认后才会将当前项目有效片段发送到外部服务，可能产生费用。完成后启动独立审核，人工核对出处并发布，点击「去练习」开始背诵。不使用 AI 也可以手工圈选和规则抽取。

当前为本机单进程版。个人凭据仅保存在本机后端进程环境变量中，退出账号不会清除，删除配置或重启后端会清除。数据库只保存模型选择和随机引用。重启后请重新填写，已失效的配置不会回退到其他服务。个人模型入口优先于账号默认，账号默认的连通性测试不验证项目个人密钥。请勿提交真实资料或密钥。

## 错题历史与间隔复习

进入「复习」查看当前项目的到期题数。点「开始到期复习」按最早到期顺序重练，也可以展开「复习计划」提前练习单题。原错题本仍只列出最近一次答错的题。答对后题目从原错题本移除，以前的错误仍在「错题历史」中，每页 20 条。

| 最近一次错误之后连续答对的次数 | 下一次复习 |
|---|---|
| 0 | 立即可练 |
| 1 | 1 天后 |
| 2 | 3 天后 |
| 3 | 7 天后 |
| 4 | 14 天后 |
| 5 及以上 | 30 天后 |

按北京时间日历日计算，从最近一次计分作答起算。同日多次作答分别计数，答错后重新从零开始。普通练习、模拟考试、自定义组卷均计入。背诵卡翻面不计分，自评后才记录。修订后的新版本独立计算，旧版、已挂起、删除或因冲突停用的题保留历史，不进入复习队列。归档后恢复项目可继续复习，永久删除项目会一并删除流水。

P2 复用 P1 开始记录的作答流水，早期只有最终状态的记录无法还原每次错误。重启 API 后 Alembic 007 自动为流水增加查询索引，无需手工导入。真实教材验收仍暂停。

## 首次启动

准备 Node.js 24、Python 3.14、Docker Compose v2。Windows PowerShell 在根目录执行：

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci --ignore-scripts
npm run db
npm run dev
~~~

再次启动只需 Docker 正常运行，执行 npm run db 和 npm run dev。网页 http://127.0.0.1:5173 ，API 文档 http://127.0.0.1:8787/docs 。Ctrl+C 停止网页和 API。单独启动服务可用 npm run api。npm run build 检查类型并构建 Vue，静态产物仍需后端。

## 数据与升级

- npm run db 只启动本机 PostgreSQL，端口 55432，卷 zhijing_pgdata。密码自动写到用户主目录 .zhijing/pg-password。请妥善保管，移除文件不会更改现有数据库密码。不要删除卷。
- 外部实例可用环境变量 DATABASE_URL 指向专用数据库，格式为 postgresql+psycopg://USER:PASSWORD@HOST:PORT/DB。此时跳过 npm run db。应用启动前自动执行 Alembic upgrade head，须有建表权限。不要使用生产数据运行测试。
- 旧联调版迁移：先停止旧服务，备份用户目录 .zhijing/demo-v1.sqlite。启动数据库，核实目标为空或允许补写，运行 node scripts/python.mjs apps.api import。只读导入同机旧记录，按档案、项目、题目去重，已有记录优先。未知题号或非法状态会触发整批回滚。旧版共享进度不会自动归属任何账号。确认归属后可用 node scripts/python.mjs apps.api claim-demo <用户名> 认领到对应账号。静态原型的浏览器记录独立，不参与迁移。
- 回退时先停止新服务并备份 PostgreSQL，使用 P1 提交 a0a2b9f 与原 SQLite 快照。新产生的数据不会自动反向同步。

## 验证

npm test 运行 pytest、原 Node 契约、浏览器联调和静态原型回归。测试使用随机 PostgreSQL schema，要求建 schema 权限。Windows 默认 Edge，Linux 默认 Google Chrome，可设置 BROWSER_PATH。仅测 Python 接口可运行 node scripts/python.mjs pytest tests/test_contract.py tests/test_storage.py。

[P4 规划与分工变更](docs/P4-plan.md) · [P3 规划](docs/P3-plan.md) · [两轮复盘](docs/P1-P2-retrospective.md) · [提交流程](CONTRIBUTING.md) · [助手约定](AGENTS.md) · [设计评审](刷题软件设计与交叉评审.md)

app/ 和知径.html 是旧版原型，使用独立的浏览器存储。正式网页位于 apps/web，服务位于 apps/api。

### 自动识别试卷与题库

在个人项目上传资料后查看分类预览。已有资料点「识别与导入」。识别采用本地规则，支持普通资料、无答案试卷、含答案试卷和题库。请核对案例背景、编号、表格和原文答案，再确认导入。只有在原始片段中能连续定位的答案才可导入，同一版本仅导入一次。无答案题仅预览。扫描件仍需核对原件、解除片段冲突、重新开启审核。导入题经独立审核和人工发布后才进入练习。
