# 知径 · Zhijing

移动优先的通用资料刷题应用。当前为 Vue 3 + Node.js 24 + SQLite 的本地单用户版。内置两套合成示例，不接入真实教材、上传解析或模型服务。

## 启动联调版

在仓库根目录使用 Node.js 24.24 运行 npm ci --ignore-scripts，再运行 npm run dev。打开 http://127.0.0.1:5173 ，按 Ctrl+C 退出。API 监听 127.0.0.1:8787，记录保存在用户主目录 .zhijing/demo-v1.sqlite，同一服务的浏览器共用记录。请勿公开部署。npm run build 检查类型并构建网页，构建产物仍需配合 API。

## 旧版静态原型（独立浏览器记录）

浏览器打开 [原型入口](app/index.html) 或下载单文件知径.html 后离线打开。点击继续练习，提交答案后查看原文，再进入复习。点击左上角切换项目。

![移动端预览](preview.png)

## 开发与测试

使用 Node.js 24 和 npm。运行 npm ci --ignore-scripts，再运行 npm test。Windows 默认使用标准路径下的 Edge，Linux 默认使用 Google Chrome。可通过环境变量 BROWSER_PATH 指定浏览器可执行文件。

[设计评审](刷题软件设计与交叉评审.md) · [提交流程](CONTRIBUTING.md) · [助手约定](AGENTS.md)

app/ 是已确认的原型快照，图标授权见 app/LICENSE-lucide.txt。正式前端位于 apps/web，后端位于 apps/api。按网页交互、项目与题库、练习与复习、后端与证据校验、上传解析的顺序推进。
