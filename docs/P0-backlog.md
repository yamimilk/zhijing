# 知径补充开发计划 · 2026-12-19

GitHub Issue 为状态来源，PR 编号为原计划的功能编号。首批 7 项 P0 和第二批 5 项 P1 已合入。P2 包含错题历史和间隔复习，见 [使用说明](../README.md#错题历史与间隔复习)。PR 12 暂停，不导入或外发真实教材。

|计划|优先级|任务|验收重点|
|---|---|---|---|
|03.1|P1|[#21 项目完整管理](https://github.com/yamimilk/zhijing/issues/21)|项目编辑、删除确认、归档恢复，跨账号隔离|
|04.1|P0|[#22 章节树与知识点管理](https://github.com/yamimilk/zhijing/issues/22)|独立数据表，支持多级章节增改、排序、移动、删除和防循环；知识点可管理并溯源|
|04.2|P1|[#23 题库批量管理](https://github.com/yamimilk/zhijing/issues/23)|编辑、批量移动删除、导入导出及错误回执|
|05.1|P0|[#24 多题型练习与判分](https://github.com/yamimilk/zhijing/issues/24)|保留填空，增加单选、多选、判断、简答、背诵卡；只用有原文依据的内容，作答后核对|
|05.2|P1|[#25 模拟考试与自定义练习](https://github.com/yamimilk/zhijing/issues/25)|按题量、章节、题型组卷和计时交卷|
|06.1|P2|[#26 错题历史和间隔复习](https://github.com/yamimilk/zhijing/issues/26)|记录每次错误及连续答对次数，按到期日重练|
|07.1|P1|[#27 答题流水与趋势](https://github.com/yamimilk/zhijing/issues/27)|保存作答历史、时长、按日期和知识点统计趋势|
|09.1|P1|[#28 AI 模型配置中心](https://github.com/yamimilk/zhijing/issues/28)|可视化提供商、模型及连通性检查，保护密钥|
|09.2|P0|[#29 全量知识点提取与重点评分](https://github.com/yamimilk/zhijing/issues/29)|覆盖项目有效片段，长文切块、去重、关联章节、说明评分依据并展示缺口|
|09.3|P0|[#30 后台异步批量生成](https://github.com/yamimilk/zhijing/issues/30)|确认外发范围，批量生成、进度、取消、失败续跑、去重，默认待审|
|09.4|P0|[#31 独立语义审核和覆盖分析](https://github.com/yamimilk/zhijing/issues/31)|独立模型核查证据、歧义、条件与冲突；不通过禁止发布；按知识点报告覆盖和缺口|
|10.1|P0|[#32 跨文档冲突与原文高亮](https://github.com/yamimilk/zhijing/issues/32)|识别跨文件数字、否定和例外差异，展示双方证据，支持人工处置与按来源定位高亮|
|11.1|P0|[#33 大文件、PDF 解析与 OCR](https://github.com/yamimilk/zhijing/issues/33)|提高上传上限，增强文本 PDF 提取、扫描页本地 OCR、页码定位及风险隔离，保留上传安全检查|
|12|暂停|[#34 软考真实资料全流程验收](https://github.com/yamimilk/zhijing/issues/34)|仅登记，暂停执行。等待用户另行授权后才使用真实资料验收，禁止上传教材至 GitHub|

## 验收顺序

1. 先验证跨账号隔离、旧版原件和冲突隔离、树结构及原文追溯，再测试全量提取与评分。
2. 使用合成文件、回环假模型检验外发确认、取消与恢复、去重和语义审核，复核未人工发布的题不会进入练习。
3. 按题型验证提交前后数据、错题与进度。用合成 PDF 验证大文件限制、扫描页及 OCR 人工核查。
4. Gemini 4 Neon 负责前端并审后端，Codex 主控、后端与前端审查，DeepSeek 实测。人工核对最新 SHA 与 CI，满足 CONTRIBUTING.md 才保留提交合并。
