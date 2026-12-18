# 知径 · Zhijing

移动优先的通用资料刷题应用。现阶段为本地演示原型，内置系统架构设计师和咖啡入门两个示例项目，练习记录保存在浏览器。尚未接入真实资料、后端或模型服务。

## 快速体验

浏览器打开 [原型入口](app/index.html) 或下载单文件知径.html 后离线打开。点击继续练习，提交答案后查看原文，再进入复习。点击左上角切换项目。

![移动端预览](preview.png)

## 开发与测试

使用 Node.js 24 和 npm。运行 npm ci --ignore-scripts，再运行 npm test。Windows 默认使用标准路径下的 Edge，Linux 默认使用 Google Chrome。可通过环境变量 BROWSER_PATH 指定浏览器可执行文件。

[设计评审](刷题软件设计与交叉评审.md) · [提交流程](CONTRIBUTING.md) · [助手约定](AGENTS.md)

app/ 是已确认的原型快照，图标授权见 app/LICENSE-lucide.txt。正式前端工程在后续 PR 建立。按网页交互、项目与题库、练习与复习、后端与证据校验、上传解析的顺序推进。
